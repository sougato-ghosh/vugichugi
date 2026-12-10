"""Session management, out-of-order sequencing, gap timeouts, idempotency, and bank pipeline."""

from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Optional

from .compiler import CompilationError, RuleCompiler
from .engine import (
    DECISION_SEVERITY,
    AccountState,
    HistoryRecord,
    HoldRecord,
    ValidationError,
    compute_fact_value,
    eval_condition,
    extract_fact_names,
    json_equal,
    validate_event_structure,
)
from .keywords import (
    ALL_GRADED_FACTS,
    MONEY_IN_TYPES,
    MONEY_OUT_TYPES,
    MONEY_TYPES,
)

ACK_BODY = {
    "decision": "ACK",
    "reason_codes": ["NONE"],
    "matched_rules": [],
    "actions": [],
}


@dataclass
class BufferedSlot:
    seq: int
    event: dict[str, Any]
    ts_epoch: int
    ts_dt: datetime
    arrived_mono: float
    done: bool = False
    result: tuple[int, dict[str, Any]] = (500, {"error": "INTERNAL"})


class SessionState:
    def __init__(
        self,
        session_id: str,
        gap_timeout_ms: int,
        hold_capacity_per_hour: int,
        accounts: dict[str, AccountState],
        default_rule: dict[str, str],
    ) -> None:
        self.session_id = session_id
        self.gap_timeout_sec = gap_timeout_ms / 1000.0
        self.hold_capacity_per_hour = hold_capacity_per_hour
        self.accounts = accounts
        self.default_rule = default_rule
        self.compiled_rules: list[dict[str, Any]] = []

        self.cond = threading.Condition()
        self.next_seq = 1
        self.draining = False
        self.gap_deadline: Optional[float] = None

        self.buffer: dict[int, BufferedSlot] = {}
        self.in_flight: dict[int, BufferedSlot] = {}
        self.payloads: dict[int, dict[str, Any]] = {}
        self.responses: dict[int, tuple[int, dict[str, Any]]] = {}

        self.history: list[HistoryRecord] = []
        self.processed_events: dict[int, dict[str, Any]] = {}
        self.open_holds: dict[int, HoldRecord] = {}
        self.confirmed_fraud_payees: set[str] = set()
        self.holds_used_in_hour: dict[tuple[date, int], int] = {}


class SessionManager:
    def __init__(self, compiler: RuleCompiler) -> None:
        self._compiler = compiler
        self._mgr_lock = threading.Lock()
        self._sessions: dict[str, SessionState] = {}

    def handle_raw_request(self, raw_body: bytes) -> tuple[int, dict[str, Any]]:
        try:
            text = raw_body.decode("utf-8")
            event = json.loads(text)
        except (UnicodeDecodeError, json.JSONDecodeError):
            return 400, {"error": "MALFORMED_JSON"}

        try:
            ts_epoch, ts_dt = validate_event_structure(event)
        except ValidationError as exc:
            return exc.status, {"error": exc.code}

        sid = event["session_id"]
        seq = event["seq"]
        ev_type = event["type"]

        with self._mgr_lock:
            session = self._sessions.get(sid)
            if session is None:
                if ev_type != "SESSION_START":
                    return 400, {"error": "UNKNOWN_SESSION"}
                cfg = event["config"]
                accounts = {
                    acc["account_id"]: AccountState(
                        account_id=acc["account_id"],
                        customer_id=acc["customer_id"],
                        available_balance=acc["balance"],
                    )
                    for acc in cfg["accounts"]
                }
                rules_obj = cfg["rules"]
                default_rule = {
                    "decision": rules_obj["default"]["decision"],
                    "reason": rules_obj["default"]["reason"],
                }
                session = SessionState(
                    session_id=sid,
                    gap_timeout_ms=cfg["gap_timeout_ms"],
                    hold_capacity_per_hour=cfg["hold_capacity_per_hour"],
                    accounts=accounts,
                    default_rule=default_rule,
                )
                self._sessions[sid] = session

        with session.cond:
            # 1. Already processed -> idempotency / PAYLOAD_MISMATCH
            if seq in session.payloads:
                if json_equal(session.payloads[seq], event):
                    return session.responses[seq]
                return 409, {"error": "PAYLOAD_MISMATCH"}

            # 2. Currently in flight -> wait for same result / PAYLOAD_MISMATCH
            if seq in session.in_flight:
                slot = session.in_flight[seq]
                if not json_equal(slot.event, event):
                    return 409, {"error": "PAYLOAD_MISMATCH"}
                while not slot.done:
                    session.cond.wait(timeout=0.5)
                return slot.result

            # 3. Currently buffered -> wait for same result / PAYLOAD_MISMATCH
            if seq in session.buffer:
                slot = session.buffer[seq]
                if not json_equal(slot.event, event):
                    return 409, {"error": "PAYLOAD_MISMATCH"}
                while not slot.done:
                    if not session.draining:
                        session.draining = True
                        try:
                            self._run_drainer(session, slot)
                        finally:
                            session.draining = False
                            session.cond.notify_all()
                    else:
                        session.cond.wait(timeout=0.5)
                return slot.result

            # 4. Account validation (400 does not consume seq)
            if ev_type in MONEY_TYPES:
                if event["account_id"] not in session.accounts:
                    return 400, {"error": "UNKNOWN_ACCOUNT"}
                if ev_type == "TRANSFER" and event["rail"] == "INTERNAL":
                    if event["counterparty"]["account_id"] not in session.accounts:
                        return 400, {"error": "UNKNOWN_ACCOUNT"}

            # 5. Stale seq check
            if seq < session.next_seq:
                return 409, {"error": "STALE_SEQ"}

            # 6. Enqueue slot into buffer
            slot = BufferedSlot(
                seq=seq,
                event=event,
                ts_epoch=ts_epoch,
                ts_dt=ts_dt,
                arrived_mono=time.monotonic(),
            )
            session.buffer[seq] = slot
            session.cond.notify_all()

            while not slot.done:
                if not session.draining:
                    session.draining = True
                    try:
                        self._run_drainer(session, slot)
                    finally:
                        session.draining = False
                        session.cond.notify_all()
                else:
                    session.cond.wait(timeout=0.5)

            return slot.result

    def _run_drainer(self, session: SessionState, my_slot: BufferedSlot) -> None:
        while not my_slot.done:
            # Drain all contiguous ready events starting at next_seq
            while session.next_seq in session.buffer:
                cur_seq = session.next_seq
                slot = session.buffer.pop(cur_seq)
                session.in_flight[cur_seq] = slot
                session.gap_deadline = None

                result = self._process_in_order(session, slot)

                session.in_flight.pop(cur_seq, None)
                session.payloads[cur_seq] = slot.event
                session.responses[cur_seq] = result
                slot.result = result
                slot.done = True
                session.next_seq += 1
                session.cond.notify_all()

            if my_slot.done or not session.buffer:
                return

            # next_seq is missing while higher seqs are waiting
            now = time.monotonic()
            if session.gap_deadline is None:
                session.gap_deadline = now + session.gap_timeout_sec

            max_wait_deadline = min(s.arrived_mono + 6.5 for s in session.buffer.values())
            deadline = min(session.gap_deadline, max_wait_deadline)
            remaining = deadline - now
            if remaining > 0:
                session.cond.wait(timeout=remaining)
                continue

            # Timed out waiting for session.next_seq
            if time.monotonic() >= max_wait_deadline and session.buffer:
                min_buffered = min(session.buffer.keys())
                if session.next_seq < min_buffered:
                    session.next_seq = min_buffered
                session.gap_deadline = None
            elif time.monotonic() >= session.gap_deadline:
                session.next_seq += 1
                session.gap_deadline = None

    def _process_in_order(
        self, session: SessionState, slot: BufferedSlot
    ) -> tuple[int, dict[str, Any]]:
        event = slot.event
        ev_type = event["type"]

        # Rule compilation can perform an external Gemini request; release cond while compiling
        if ev_type in ("SESSION_START", "RULES_UPDATE"):
            ruleset = event["config"]["rules"] if ev_type == "SESSION_START" else event["rules"]
            session.cond.release()
            try:
                compiled = self._compiler.compile_ruleset(ruleset)
                comp_err = False
            except CompilationError:
                compiled = []
                comp_err = True
            finally:
                session.cond.acquire()

            if comp_err:
                return 422, {"error": "COMPILATION_FAILED"}

            session.default_rule = {
                "decision": ruleset["default"]["decision"],
                "reason": ruleset["default"]["reason"],
            }
            session.compiled_rules = compiled
            return 200, dict(ACK_BODY)

        if ev_type == "SESSION_END":
            return 200, dict(ACK_BODY)

        if ev_type == "ANALYST_VERDICT":
            self._apply_analyst_verdict(session, event)
            self._record_history(session, slot)
            return 200, dict(ACK_BODY)

        if ev_type not in MONEY_TYPES:
            self._record_history(session, slot)
            return 200, dict(ACK_BODY)

        # Money events
        return 200, self._process_money_event(session, slot)

    def _apply_analyst_verdict(self, session: SessionState, event: dict[str, Any]) -> None:
        ref_seq = event["ref_seq"]
        verdict = event["verdict"]

        # Confirmed fraud payee on any processed TRANSFER regardless of earlier decision
        if verdict == "FRAUD":
            ref_ev = session.processed_events.get(ref_seq)
            if ref_ev is not None and ref_ev["type"] == "TRANSFER":
                session.confirmed_fraud_payees.add(ref_ev["counterparty"]["account_id"])

        hold = session.open_holds.pop(ref_seq, None)
        if hold is None:
            return

        if verdict == "FRAUD":
            session.accounts[hold.account_id].available_balance += hold.amount
        elif verdict == "LEGIT":
            if hold.event_type == "TRANSFER" and hold.rail == "INTERNAL" and hold.counterparty_account_id:
                session.accounts[hold.counterparty_account_id].available_balance += hold.amount

    def _record_history(self, session: SessionState, slot: BufferedSlot) -> None:
        session.processed_events[slot.seq] = slot.event
        session.history.append(
            HistoryRecord(
                seq=slot.seq,
                epoch=slot.ts_epoch,
                dt=slot.ts_dt,
                event=slot.event,
            )
        )

    def _process_money_event(
        self, session: SessionState, slot: BufferedSlot
    ) -> dict[str, Any]:
        event = slot.event
        ev_type = event["type"]
        acc = session.accounts[event["account_id"]]
        amount = event["amount"]

        # Step 1: Money coming in
        if ev_type in MONEY_IN_TYPES:
            acc.available_balance += amount
            self._record_history(session, slot)
            return {
                "decision": "APPROVE",
                "reason_codes": ["NONE"],
                "matched_rules": [],
                "actions": [],
                "balance_after": acc.available_balance,
                "facts": {},
                "explanation": f"APPROVE incoming {ev_type} of {amount} Taka; credited to {acc.account_id}.",
            }

        # Step 2: Frozen account
        if acc.frozen:
            self._record_history(session, slot)
            return {
                "decision": "DECLINE",
                "reason_codes": ["ACCOUNT_FROZEN"],
                "matched_rules": [],
                "actions": [],
                "balance_after": acc.available_balance,
                "facts": {},
                "explanation": f"DECLINE {ev_type} of {amount} Taka because account {acc.account_id} is frozen.",
            }

        # Step 3: Insufficient funds
        if acc.available_balance < amount:
            self._record_history(session, slot)
            return {
                "decision": "DECLINE",
                "reason_codes": ["INSUFFICIENT_FUNDS"],
                "matched_rules": [],
                "actions": [],
                "balance_after": acc.available_balance,
                "facts": {},
                "explanation": (
                    f"DECLINE {ev_type} of {amount} Taka due to insufficient funds "
                    f"(available balance {acc.available_balance})."
                ),
            }

        # Step 4: Rule engine
        enabled_rules = [r for r in session.compiled_rules if r["enabled"]]
        referenced_facts: set[str] = set()
        for r in enabled_rules:
            extract_fact_names(r["when"], referenced_facts)

        all_fact_values: dict[str, Any] = {}
        graded_facts: dict[str, Any] = {}
        for fname in referenced_facts:
            val = compute_fact_value(
                fname,
                event,
                slot.ts_epoch,
                slot.ts_dt,
                session.accounts,
                session.confirmed_fraud_payees,
                session.history,
            )
            all_fact_values[fname] = val
            if fname in ALL_GRADED_FACTS:
                graded_facts[fname] = val

        matched_rules: list[dict[str, Any]] = []
        for r in enabled_rules:
            if eval_condition(r["when"], all_fact_values):
                matched_rules.append(r)
                if r["stop"]:
                    break

        if not matched_rules:
            decision = session.default_rule["decision"]
            raw_reasons = [session.default_rule["reason"]]
        else:
            best_dec = "APPROVE"
            raw_reasons = []
            for mr in matched_rules:
                mdec = mr["then"]["decision"]
                if DECISION_SEVERITY[mdec] > DECISION_SEVERITY[best_dec]:
                    best_dec = mdec
                raw_reasons.append(mr["then"]["reason"])
            decision = best_dec

        reason_codes: list[str] = []
        for rc in raw_reasons:
            if rc != "NONE" and rc not in reason_codes:
                reason_codes.append(rc)
        if not reason_codes:
            reason_codes = ["NONE"]

        matched_rule_ids = [mr["id"] for mr in matched_rules]

        # Step 5: Hold capacity
        if decision == "HOLD":
            hour_key = (slot.ts_dt.date(), slot.ts_dt.hour)
            used = session.holds_used_in_hour.get(hour_key, 0)
            if used >= session.hold_capacity_per_hour:
                decision = "APPROVE"
                reason_codes = ["HOLD_CAPACITY_EXCEEDED"]
            else:
                session.holds_used_in_hour[hour_key] = used + 1

        # Step 6: Freeze
        actions: list[dict[str, str]] = []
        if decision == "DECLINE" and any(
            mr["then"]["decision"] == "DECLINE" and mr["then"].get("freeze", False)
            for mr in matched_rules
        ):
            actions = [{"type": "FREEZE", "account_id": acc.account_id}]
            acc.frozen = True

        # Step 7: Apply money effect and store
        if decision == "APPROVE":
            acc.available_balance -= amount
            if ev_type == "TRANSFER" and event["rail"] == "INTERNAL":
                recv_acc = session.accounts[event["counterparty"]["account_id"]]
                recv_acc.available_balance += amount
        elif decision == "HOLD":
            acc.available_balance -= amount
            session.open_holds[slot.seq] = HoldRecord(
                seq=slot.seq,
                account_id=acc.account_id,
                amount=amount,
                event_type=ev_type,
                counterparty_account_id=event["counterparty"]["account_id"] if ev_type == "TRANSFER" else None,
                rail=event["rail"] if ev_type == "TRANSFER" else None,
            )

        self._record_history(session, slot)

        facts_summary = ", ".join(
            f"{k}={json.dumps(v)}" for k, v in graded_facts.items()
        )
        rules_summary = ", ".join(matched_rule_ids) if matched_rule_ids else "default"
        explanation = (
            f"{decision} by {rules_summary} ({', '.join(reason_codes)}); "
            f"facts: {facts_summary or 'none'}."
        )

        return {
            "decision": decision,
            "reason_codes": reason_codes,
            "matched_rules": matched_rule_ids,
            "actions": actions,
            "balance_after": acc.available_balance,
            "facts": graded_facts,
            "explanation": explanation,
        }
