"""Grader simulator treating a running Night Watch server (e.g. http://127.0.0.1:8000) as a submission."""

from __future__ import annotations

import json
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import requests

NIGHT_0_PATH = Path(__file__).resolve().parent.parent / "problem_set" / "Night_Watch_Night_0.json"

WEIGHTS = {
    "Facts & features": 18,
    "Rule engine": 14,
    "Concurrency": 12,
    "Out-of-order handling": 12,
    "Consequences (Taka)": 12,
    "Ledger": 10,
    "Idempotency": 9,
    "Validation": 7,
    "Isolation": 6,
}


class ScoreBoard:
    def __init__(self) -> None:
        self.passed = {k: 0 for k in WEIGHTS}
        self.total = {k: 0 for k in WEIGHTS}
        self.failures: list[str] = []
        self.max_latency_s = 0.0

    def check(self, dim: str, label: str, actual: Any, expected: Any) -> None:
        self.total[dim] += 1
        if actual == expected:
            self.passed[dim] += 1
        else:
            self.failures.append(f"[{dim}] {label}: got {actual!r}, expected {expected!r}")

    def record_latency(self, dt: float) -> None:
        if dt > self.max_latency_s:
            self.max_latency_s = dt

    def report(self) -> int:
        print("\n=== NIGHT WATCH GRADER SIMULATION REPORT ===")
        total_marks = 0.0
        for dim, weight in WEIGHTS.items():
            t = self.total[dim]
            p = self.passed[dim]
            m = (weight * p / t) if t > 0 else weight
            total_marks += m
            print(f"  {dim:24s}: {p:3d}/{t:<3d} checks  ->  {m:5.2f} / {weight}")
        print(f"  {'TOTAL':24s}: {total_marks:6.2f} / 100.00")
        print(f"  Max HTTP /decide latency: {self.max_latency_s:.3f} s (limit 8.000 s)")
        if self.failures:
            print(f"\nFAILURES ({len(self.failures)}):")
            for f in self.failures[:25]:
                print("  -", f)
            return 1
        print("\nALL CHECKS PASSED!")
        return 0


def post_event(base_url: str, payload: Any, sb: ScoreBoard, raw_bytes: bytes | None = None) -> tuple[int, dict, float]:
    t0 = time.monotonic()
    if raw_bytes is not None:
        r = requests.post(
            f"{base_url}/decide",
            data=raw_bytes,
            headers={"Content-Type": "application/json"},
            timeout=8.5,
        )
    else:
        r = requests.post(f"{base_url}/decide", json=payload, timeout=8.5)
    dt = time.monotonic() - t0
    sb.record_latency(dt)
    assert dt < 8.0, f"HTTP request exceeded 8s timeout: {dt:.2f}s"
    return r.status_code, r.json(), dt


def cust(cid: str, avg: int = 30000, home: str = "Dhaka", seg: str = "SALARIED", age: str = "26-35") -> dict:
    return {
        "id": cid,
        "segment": seg,
        "age_band": age,
        "account_age_days": 730,
        "last_active_days": 5,
        "avg_monthly_out": avg,
        "home_geo": home,
    }


def run_night_0_live(base_url: str, run_id: str, sb: ScoreBoard) -> None:
    data = json.loads(NIGHT_0_PATH.read_text(encoding="utf-8"))
    deliveries = data["deliveries"]
    sid = f"S-N0-{run_id}"

    # Clone and rewrite session_id so repeated runs work against same server process
    def clone(ev: dict) -> dict:
        c = json.loads(json.dumps(ev))
        c["session_id"] = sid
        return c

    i = 0
    while i < len(deliveries):
        d = deliveries[i]
        if d["wave"] == "ooo":
            wave_items = []
            block = d["block"]
            while i < len(deliveries) and deliveries[i].get("wave") == "ooo" and deliveries[i].get("block") == block:
                wave_items.append(deliveries[i])
                i += 1

            def _send(item, delay):
                time.sleep(delay)
                return post_event(base_url, clone(item["event"]), sb)

            with ThreadPoolExecutor(max_workers=len(wave_items)) as pool:
                futs = [pool.submit(_send, item, idx * 0.04) for idx, item in enumerate(wave_items)]
                resps = [f.result() for f in futs]

            for item, (st, body, _) in zip(wave_items, resps):
                exp = item["body"]
                sb.check("Out-of-order handling", f"N0 seq={item['event']['seq']} status", st, item["status"])
                sb.check("Out-of-order handling", f"N0 seq={item['event']['seq']} decision", body.get("decision"), exp["decision"])
        else:
            ev = clone(d["event"])
            st, body, _ = post_event(base_url, ev, sb)
            exp = d["body"]
            dim = "Rule engine" if ev["type"] == "TRANSFER" else "Ledger"
            sb.check(dim, f"N0 seq={ev['seq']} status", st, d["status"])
            sb.check(dim, f"N0 seq={ev['seq']} decision", body.get("decision"), exp["decision"])
            sb.check(dim, f"N0 seq={ev['seq']} reason_codes", body.get("reason_codes"), exp["reason_codes"])
            sb.check(dim, f"N0 seq={ev['seq']} matched_rules", body.get("matched_rules"), exp["matched_rules"])
            sb.check(dim, f"N0 seq={ev['seq']} actions", body.get("actions"), exp["actions"])
            if "balance_after" in exp:
                sb.check("Ledger", f"N0 seq={ev['seq']} balance_after", body.get("balance_after"), exp["balance_after"])
            if "facts" in exp:
                for fk, fv in exp["facts"].items():
                    sb.check("Facts & features", f"N0 seq={ev['seq']} fact {fk}", body.get("facts", {}).get(fk), fv)
            i += 1


def run_hidden_night_a_rules_and_taka(base_url: str, run_id: str, sb: ScoreBoard) -> None:
    """Tests unseen natural-English rules, Bangla contains_any, type mismatches, unknown facts, verdicts, and Taka."""
    sid = f"S-HA-{run_id}"
    start = {
        "session_id": sid,
        "seq": 1,
        "type": "SESSION_START",
        "ts": "2026-12-10T23:50:00+06:00",
        "received_at": "2026-12-10T23:50:00+06:00",
        "config": {
            "night_start": "2026-12-10T23:50:00+06:00",
            "night_end": "2026-12-11T04:00:00+06:00",
            "hold_capacity_per_hour": 1,
            "gap_timeout_ms": 1500,
            "accounts": [
                {"account_id": "A-1", "customer_id": "C-1", "balance": 100000},
                {"account_id": "A-2", "customer_id": "C-2", "balance": 20000},
            ],
            "rules": {
                "version": "HA-1",
                "default": {"decision": "APPROVE", "reason": "NONE"},
                "rules": [
                    {
                        "id": "R-SCAM",
                        "priority": 10,
                        "enabled": True,
                        "text": 'Hold it for the analysts as a social engineering scam when both the customer is elderly customers and the memo contains any of these, ignoring case: "জরুরি", "investment". Once that matches, keep checking the rest.',
                    },
                    {
                        "id": "R-TYPE-MISMATCH",
                        "priority": 15,
                        "enabled": True,
                        "text": "If whether the payee is new equals the number 1, decline it as mule activity, and don't check any further rules.",
                    },
                    {
                        "id": "R-UNKNOWN-FACT",
                        "priority": 20,
                        "enabled": True,
                        "text": "If the customer's risk score is 90 or more, decline it as card testing, and don't check any further rules.",
                    },
                ],
            },
        },
    }
    st, body, _ = post_event(base_url, start, sb)
    sb.check("Rule engine", "HA start status", st, 200)

    # seq 2: elderly customer with Bangla memo "জরুরি টাকা" -> R-SCAM matches (HOLD); R-TYPE-MISMATCH false (bool != 1); R-UNKNOWN-FACT false (missing)
    ev2 = {
        "session_id": sid,
        "seq": 2,
        "type": "TRANSFER",
        "ts": "2026-12-10T23:55:00+06:00",
        "received_at": "2026-12-10T23:55:01+06:00",
        "customer": cust("C-1", avg=25000, home="Rajshahi", seg="ELDERLY", age="60+"),
        "account_id": "A-1",
        "amount": 10000,
        "rail": "INTERNAL",
        "device_id": "D-1",
        "geo": "Rajshahi",
        "counterparty": {"account_id": "A-2", "bank": "ByteCity", "name": "C2", "first_seen": None},
        "memo": "জরুরি টাকা",
    }
    st, b2, _ = post_event(base_url, ev2, sb)
    sb.check("Rule engine", "HA seq=2 decision", b2.get("decision"), "HOLD")
    sb.check("Rule engine", "HA seq=2 reason_codes", b2.get("reason_codes"), ["SOCIAL_ENGINEERING_SCAM"])
    sb.check("Rule engine", "HA seq=2 matched_rules", b2.get("matched_rules"), ["R-SCAM"])
    sb.check("Facts & features", "HA seq=2 counterparty.is_new", b2.get("facts", {}).get("counterparty.is_new"), True)
    sb.check("Ledger", "HA seq=2 balance_after", b2.get("balance_after"), 90000)

    # seq 3: another R-SCAM match in same hour 23 -> HOLD_CAPACITY_EXCEEDED -> becomes APPROVE!
    ev3 = {
        "session_id": sid,
        "seq": 3,
        "type": "TRANSFER",
        "ts": "2026-12-10T23:58:00+06:00",
        "received_at": "2026-12-10T23:58:00+06:00",
        "customer": cust("C-1", avg=25000, home="Rajshahi", seg="ELDERLY", age="60+"),
        "account_id": "A-1",
        "amount": 5000,
        "rail": "NPSB",
        "device_id": "D-1",
        "geo": "Rajshahi",
        "counterparty": {"account_id": "X-BAD", "bank": "EBL", "name": "Scammer", "first_seen": None},
        "memo": "INVESTMENT scheme",
    }
    st, b3, _ = post_event(base_url, ev3, sb)
    sb.check("Ledger", "HA seq=3 hold capacity exceeded", b3.get("decision"), "APPROVE")
    sb.check("Ledger", "HA seq=3 reason_codes", b3.get("reason_codes"), ["HOLD_CAPACITY_EXCEEDED"])
    sb.check("Ledger", "HA seq=3 matched_rules preserved", b3.get("matched_rules"), ["R-SCAM"])
    sb.check("Ledger", "HA seq=3 balance_after", b3.get("balance_after"), 85000)

    # seq 4: ANALYST_VERDICT LEGIT on seq 2 -> credits A-2 (20000 -> 30000)
    st, _, _ = post_event(base_url, {
        "session_id": sid, "seq": 4, "type": "ANALYST_VERDICT",
        "ts": "2026-12-11T00:01:00+06:00", "received_at": "2026-12-11T00:01:00+06:00",
        "ref_seq": 2, "verdict": "LEGIT",
    }, sb)
    sb.check("Ledger", "HA seq=4 verdict", st, 200)

    # seq 5: ANALYST_VERDICT FRAUD on seq 3 (which was APPROVED) -> sets confirmed_fraud for X-BAD
    st, _, _ = post_event(base_url, {
        "session_id": sid, "seq": 5, "type": "ANALYST_VERDICT",
        "ts": "2026-12-11T00:02:00+06:00", "received_at": "2026-12-11T00:02:00+06:00",
        "ref_seq": 3, "verdict": "FRAUD",
    }, sb)
    sb.check("Ledger", "HA seq=5 verdict", st, 200)

    # seq 6: RULES_UPDATE adding confirmed_fraud check & f.out_sum_30m_inc
    st, _, _ = post_event(base_url, {
        "session_id": sid, "seq": 6, "type": "RULES_UPDATE",
        "ts": "2026-12-11T00:03:00+06:00", "received_at": "2026-12-11T00:03:00+06:00",
        "rules": {
            "version": "HA-2",
            "default": {"decision": "APPROVE", "reason": "NONE"},
            "rules": [
                {
                    "id": "R-CONFIRMED",
                    "priority": 5,
                    "enabled": True,
                    "text": "If the bank's analysts have confirmed this payee as a fraudster, decline it as mule activity, freeze the account, and don't check any further rules.",
                },
                {
                    "id": "R-SUM-INC",
                    "priority": 10,
                    "enabled": True,
                    "text": "If the sum of outgoing payments (transfers, MFS cash-outs, card payments or bill payments) from the same account in the 30 minutes before this one (the current event also counts) is 40000 Taka or more, hold it for the analysts as a dormant reactivation, and keep checking the rest.",
                },
            ],
        },
    }, sb)
    sb.check("Rule engine", "HA seq=6 rules update", st, 200)

    # seq 7: A-2 sends 25000 to X-BAD -> confirmed_fraud=True -> DECLINE + FREEZE!
    ev7 = {
        "session_id": sid, "seq": 7, "type": "TRANSFER",
        "ts": "2026-12-11T00:05:00+06:00", "received_at": "2026-12-11T00:05:00+06:00",
        "customer": cust("C-2", avg=10000, home="Dhaka"),
        "account_id": "A-2", "amount": 25000, "rail": "NPSB", "device_id": "D-2", "geo": "Dhaka",
        "counterparty": {"account_id": "X-BAD", "bank": "EBL", "name": "Scammer", "first_seen": None},
    }
    st, b7, _ = post_event(base_url, ev7, sb)
    sb.check("Consequences (Taka)", "HA seq=7 fraud stopped", b7.get("decision"), "DECLINE")
    sb.check("Ledger", "HA seq=7 freeze action", b7.get("actions"), [{"type": "FREEZE", "account_id": "A-2"}])
    sb.check("Ledger", "HA seq=7 A-2 balance_after", b7.get("balance_after"), 30000)
    sb.check("Facts & features", "HA seq=7 confirmed_fraud", b7.get("facts", {}).get("counterparty.confirmed_fraud"), True)

    # seq 8: A-1 (not frozen) sends 30000 in hour 00 -> f.out_sum_30m_inc = 10000 + 5000 + 30000 = 45000 >= 40000 -> HOLD (hour 00 capacity reset!)
    ev8 = {
        "session_id": sid, "seq": 8, "type": "TRANSFER",
        "ts": "2026-12-11T00:10:00+06:00", "received_at": "2026-12-11T00:10:00+06:00",
        "customer": cust("C-1", avg=25000, home="Rajshahi", seg="ELDERLY", age="60+"),
        "account_id": "A-1", "amount": 30000, "rail": "NPSB", "device_id": "D-1", "geo": "Rajshahi",
        "counterparty": {"account_id": "X-OK", "bank": "DBBL", "name": "Honest", "first_seen": "2026-12-01"},
    }
    st, b8, _ = post_event(base_url, ev8, sb)
    sb.check("Facts & features", "HA seq=8 f.out_sum_30m_inc", b8.get("facts", {}).get("f.out_sum_30m_inc"), 45000)
    sb.check("Ledger", "HA seq=8 midnight hold cap reset", b8.get("decision"), "HOLD")

    # Idempotency check: resend seq 2 after RULES_UPDATE -> must return original HA-1 response!
    st_dup, b2_dup, _ = post_event(base_url, ev2, sb)
    sb.check("Idempotency", "HA dup seq=2 status", st_dup, 200)
    sb.check("Idempotency", "HA dup seq=2 matches original", b2_dup, b2)


def run_hidden_night_b_rush_ooo_drop_validation(base_url: str, run_id: str, sb: ScoreBoard) -> None:
    """Tests 30-request rush concurrency, dropped seq + late copy >= 4s, validation 400s, and session isolation."""
    sid = f"S-HB-{run_id}"

    # Validation checks before session exists
    st, b, _ = post_event(base_url, None, sb, raw_bytes=b"{invalid")
    sb.check("Validation", "MALFORMED_JSON", (st, b), (400, {"error": "MALFORMED_JSON"}))

    st, b, _ = post_event(base_url, {
        "session_id": sid, "seq": 1, "type": "LOGIN",
        "ts": "2026-12-10T22:00:00+06:00", "received_at": "2026-12-10T22:00:00+06:00",
        "customer": cust("C-1"), "device_id": "D-1", "geo": "Dhaka", "success": True,
    }, sb)
    sb.check("Validation", "UNKNOWN_SESSION", (st, b), (400, {"error": "UNKNOWN_SESSION"}))

    # Start session with balance 15000
    st, _, _ = post_event(base_url, {
        "session_id": sid, "seq": 1, "type": "SESSION_START",
        "ts": "2026-12-10T22:00:00+06:00", "received_at": "2026-12-10T22:00:00+06:00",
        "config": {
            "night_start": "2026-12-10T22:00:00+06:00",
            "night_end": "2026-12-11T04:00:00+06:00",
            "hold_capacity_per_hour": 5,
            "gap_timeout_ms": 1500,
            "accounts": [{"account_id": "A-1", "customer_id": "C-1", "balance": 15000}],
            "rules": {"version": "HB-1", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": []},
        },
    }, sb)
    sb.check("Isolation", "HB session start", st, 200)

    # Invalid event on seq=2 (UNKNOWN_ACCOUNT) must NOT consume seq=2
    st, b, _ = post_event(base_url, {
        "session_id": sid, "seq": 2, "type": "BILL_PAY",
        "ts": "2026-12-10T22:01:00+06:00", "received_at": "2026-12-10T22:01:00+06:00",
        "customer": cust("C-1"), "account_id": "A-NOPE", "amount": 500, "biller_category": "GAS",
    }, sb)
    sb.check("Validation", "UNKNOWN_ACCOUNT", (st, b), (400, {"error": "UNKNOWN_ACCOUNT"}))

    # Now DROP seq=2 and send seq=3 -> waits ~1.5s gap timeout, then succeeds
    ev3 = {
        "session_id": sid, "seq": 3, "type": "BILL_PAY",
        "ts": "2026-12-10T22:02:00+06:00", "received_at": "2026-12-10T22:02:00+06:00",
        "customer": cust("C-1"), "account_id": "A-1", "amount": 5000, "biller_category": "GAS",
    }
    t_give_up_start = time.monotonic()
    st, b3, dt3 = post_event(base_url, ev3, sb)
    sb.check("Out-of-order handling", "HB dropped seq=2 gap timeout status", st, 200)
    sb.check("Out-of-order handling", "HB seq=3 waited >= 1.4s", dt3 >= 1.4, True)
    sb.check("Isolation", "HB A-1 balance after seq=3", b3.get("balance_after"), 10000)

    # Rush hour: 25 concurrent requests seq=4..28 of 1000 each on balance 10000 -> 10 APPROVE, 15 INSUFFICIENT_FUNDS
    rush_events = [
        {
            "session_id": sid, "seq": k, "type": "BILL_PAY",
            "ts": f"2026-12-10T22:03:{k:02d}+06:00",
            "received_at": f"2026-12-10T22:03:{k:02d}+06:00",
            "customer": cust("C-1"), "account_id": "A-1", "amount": 1000, "biller_category": "WATER",
        }
        for k in range(4, 29)
    ]
    with ThreadPoolExecutor(max_workers=25) as pool:
        rush_resps = list(pool.map(lambda e: post_event(base_url, e, sb), reversed(rush_events)))

    approves = sum(1 for _, body, _ in rush_resps if body.get("decision") == "APPROVE")
    declines = sum(1 for _, body, _ in rush_resps if body.get("reason_codes") == ["INSUFFICIENT_FUNDS"])
    sb.check("Concurrency", "HB 25-req rush approves", approves, 10)
    sb.check("Concurrency", "HB 25-req rush insufficient_funds", declines, 15)

    # PAYLOAD_MISMATCH on seq=3
    ev3_diff = dict(ev3)
    ev3_diff["amount"] = 1234
    st_mm, b_mm, _ = post_event(base_url, ev3_diff, sb)
    sb.check("Idempotency", "HB PAYLOAD_MISMATCH", (st_mm, b_mm), (409, {"error": "PAYLOAD_MISMATCH"}))

    # Wait until >= 4.1s after seq=2 slot was given up, then send late copy of seq=2 -> 409 STALE_SEQ
    elapsed_since_drop = time.monotonic() - t_give_up_start
    if elapsed_since_drop < 4.1:
        time.sleep(4.1 - elapsed_since_drop)
    st_late, b_late, _ = post_event(base_url, {
        "session_id": sid, "seq": 2, "type": "BILL_PAY",
        "ts": "2026-12-10T22:01:00+06:00", "received_at": "2026-12-10T22:10:00+06:00",
        "customer": cust("C-1"), "account_id": "A-1", "amount": 500, "biller_category": "GAS",
    }, sb)
    sb.check("Out-of-order handling", "HB late dropped seq=2 STALE_SEQ", (st_late, b_late), (409, {"error": "STALE_SEQ"}))


def main() -> int:
    base_url = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "http://127.0.0.1:8000"
    print(f"Simulating Night Watch grader against {base_url} ...")

    # 1. Health readiness check
    t0 = time.monotonic()
    r = requests.get(f"{base_url}/health", timeout=10)
    print(f"GET /health -> {r.status_code} {r.text} ({time.monotonic() - t0:.3f}s)")
    if r.status_code != 200 or r.json() != {"status": "ok"}:
        print("ERROR: /health did not return 200 {\"status\":\"ok\"}")
        return 1

    sb = ScoreBoard()
    run_id = uuid.uuid4().hex[:6]

    # Run all three nights concurrently, just like the real grader!
    with ThreadPoolExecutor(max_workers=3) as pool:
        f0 = pool.submit(run_night_0_live, base_url, run_id, sb)
        fa = pool.submit(run_hidden_night_a_rules_and_taka, base_url, run_id, sb)
        fb = pool.submit(run_hidden_night_b_rush_ooo_drop_validation, base_url, run_id, sb)
        f0.result()
        fa.result()
        fb.result()

    return sb.report()


if __name__ == "__main__":
    raise SystemExit(main())
