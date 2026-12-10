import asyncio
import random
import statistics
import sys
import time
import uuid
from dataclasses import dataclass, field
import httpx

BASE_URL = (
    sys.argv[1].rstrip("/")
    if len(sys.argv) > 1
    else "https://night-watch-490655879488.asia-southeast1.run.app"
)
RUN_ID = uuid.uuid4().hex[:6]

CUST_1 = {
    "id": "C-1",
    "segment": "SALARIED",
    "age_band": "26-35",
    "avg_monthly_out": 30000,
    "home_geo": "Dhaka",
    "account_age_days": 500,
    "last_active_days": 1,
}

CUST_2 = {
    "id": "C-2",
    "segment": "ELDERLY",
    "age_band": "60+",
    "avg_monthly_out": 20000,
    "home_geo": "Rajshahi",
    "account_age_days": 1460,
    "last_active_days": 365,
}

CUST_3 = {
    "id": "C-3",
    "segment": "BUSINESS",
    "age_band": "36-45",
    "avg_monthly_out": 100000,
    "home_geo": "Chittagong",
    "account_age_days": 900,
    "last_active_days": 2,
}


@dataclass
class BossScore:
    passed: int = 0
    total: int = 0
    failures: list[str] = field(default_factory=list)
    latencies: list[float] = field(default_factory=list)

    def check(self, cond: bool, label: str, detail: str = ""):
        self.total += 1
        if cond:
            self.passed += 1
        else:
            msg = f"{label}" + (f" -> {detail}" if detail else "")
            self.failures.append(msg)
            print(f"  [FAIL] {msg}")

    def check_eq(self, actual, expected, label: str):
        self.check(actual == expected, label, f"expected={expected!r}, actual={actual!r}")

    def report(self):
        p50 = statistics.median(self.latencies) if self.latencies else 0.0
        sorted_lat = sorted(self.latencies)
        p95 = sorted_lat[int(0.95 * (len(sorted_lat) - 1))] if sorted_lat else 0.0
        mx = max(self.latencies) if self.latencies else 0.0
        print("\n" + "=" * 74)
        print(f"SUPER BOSS EVALUATION REPORT  (run={RUN_ID})")
        print("=" * 74)
        print(f"  CHECKS PASSED : {self.passed} / {self.total}")
        print(f"  FAILURES      : {len(self.failures)}")
        print(f"  LATENCY       : p50={p50:.3f}s | p95={p95:.3f}s | max={mx:.3f}s (limit 8.000s)")
        print("=" * 74)
        if self.failures:
            print("\nREMAINING LOOPHOLES:")
            for i, f in enumerate(self.failures, 1):
                print(f"  {i:>2}. {f}")
        else:
            print("\nSUPER BOSS CLEARED: ALL CHECKS PASSED.")


SCORE = BossScore()


def sid(tag: str) -> str:
    return f"SB-{RUN_ID}-{tag}"


async def post_json(client: httpx.AsyncClient, payload: dict) -> tuple[int, dict, float]:
    t0 = time.perf_counter()
    try:
        r = await client.post(f"{BASE_URL}/decide", json=payload)
        dt = time.perf_counter() - t0
        SCORE.latencies.append(dt)
        try:
            body = r.json()
        except Exception:
            body = {"_raw": r.text[:250]}
        if dt >= 8.0:
            SCORE.check(False, f"8s timeout breached on {payload.get('session_id')} seq={payload.get('seq')}", f"{dt:.2f}s")
        return r.status_code, body, dt
    except Exception as exc:
        dt = time.perf_counter() - t0
        SCORE.latencies.append(dt)
        SCORE.check(False, f"HTTP exception on {payload.get('session_id')} seq={payload.get('seq')}", repr(exc))
        return 0, {}, dt


# ==============================================================================
# BOSS 1: ALL 22 REMAINING KEYWORD TABLE FEATURES + RETROACTIVE RULES_UPDATE
# ==============================================================================
async def boss_1_remaining_22_features(client: httpx.AsyncClient):
    print("\n[Boss 1/5] Remaining 22 Keyword Table Features + Retroactive RULES_UPDATE + Declined History...")
    s = sid("F22")

    st, _, _ = await post_json(client, {
        "session_id": s, "seq": 1, "type": "SESSION_START",
        "ts": "2026-12-10T21:55:00+06:00", "received_at": "2026-12-10T21:55:00+06:00",
        "config": {
            "night_start": "2026-12-10T21:55:00+06:00",
            "night_end": "2026-12-11T04:00:00+06:00",
            "hold_capacity_per_hour": 5,
            "gap_timeout_ms": 1500,
            "accounts": [
                {"account_id": "A-1", "customer_id": "C-1", "balance": 200000},
                {"account_id": "A-2", "customer_id": "C-2", "balance": 200000},
                {"account_id": "A-3", "customer_id": "C-3", "balance": 200000},
            ],
            "rules": {"version": "EMPTY", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": []},
        },
    })
    SCORE.check_eq(st, 200, "Boss1 SESSION_START")

    # Populate diverse history BEFORE any rules exist!
    history_events = [
        # seq 2 (22:00:00): SUCCEEDED login C-1 on D-1
        {"session_id": s, "seq": 2, "type": "LOGIN", "ts": "2026-12-10T22:00:00+06:00", "received_at": "2026-12-10T22:00:00+06:00",
         "customer": CUST_1, "device_id": "D-1", "geo": "Dhaka", "success": True},
        # seq 3 (22:05:00): FAILED login C-1 on D-2
        {"session_id": s, "seq": 3, "type": "LOGIN", "ts": "2026-12-10T22:05:00+06:00", "received_at": "2026-12-10T22:05:00+06:00",
         "customer": CUST_1, "device_id": "D-2", "geo": "Dhaka", "success": False},
        # seq 4 (22:10:00): DEVICE_CHANGE C-1 D-1 -> D-NEW
        {"session_id": s, "seq": 4, "type": "DEVICE_CHANGE", "ts": "2026-12-10T22:10:00+06:00", "received_at": "2026-12-10T22:10:00+06:00",
         "customer": CUST_1, "old_device_id": "D-1", "new_device_id": "D-NEW"},
        # seq 5 (22:12:00): PASSWORD_RESET C-1 CALL_CENTER
        {"session_id": s, "seq": 5, "type": "PASSWORD_RESET", "ts": "2026-12-10T22:12:00+06:00", "received_at": "2026-12-10T22:12:00+06:00",
         "customer": CUST_1, "device_id": "D-NEW", "method": "CALL_CENTER"},
        # seq 6 (22:15:00): MFS_CASHOUT A-1 12000
        {"session_id": s, "seq": 6, "type": "MFS_CASHOUT", "ts": "2026-12-10T22:15:00+06:00", "received_at": "2026-12-10T22:15:00+06:00",
         "customer": CUST_1, "account_id": "A-1", "amount": 12000, "agent_id": "AG-1", "geo": "Dhaka"},
        # seq 7 (22:18:00): TRANSFER A-1 15000 on D-2 to X-MULE
        {"session_id": s, "seq": 7, "type": "TRANSFER", "ts": "2026-12-10T22:18:00+06:00", "received_at": "2026-12-10T22:18:00+06:00",
         "customer": CUST_1, "account_id": "A-1", "amount": 15000, "rail": "NPSB", "device_id": "D-2", "geo": "Dhaka",
         "counterparty": {"account_id": "X-MULE", "bank": "EBL", "name": "Mule", "first_seen": None}},
        # seq 8 (22:20:00): TRANSFER A-2 5000 on D-2 to X-MULE (<10000 so excluded from dev_big_60m)
        {"session_id": s, "seq": 8, "type": "TRANSFER", "ts": "2026-12-10T22:20:00+06:00", "received_at": "2026-12-10T22:20:00+06:00",
         "customer": CUST_2, "account_id": "A-2", "amount": 5000, "rail": "NPSB", "device_id": "D-2", "geo": "Rajshahi",
         "counterparty": {"account_id": "X-MULE", "bank": "EBL", "name": "Mule", "first_seen": None}},
        # seq 9 (22:22:00): CARD_TXN A-1 500 on CARD-1
        {"session_id": s, "seq": 9, "type": "CARD_TXN", "ts": "2026-12-10T22:22:00+06:00", "received_at": "2026-12-10T22:22:00+06:00",
         "customer": CUST_1, "account_id": "A-1", "amount": 500, "card_id": "CARD-1",
         "merchant": {"id": "M-1", "category": "GROCERY", "country": "BD"}, "entry_mode": "ONLINE"},
        # seq 10 (22:25:00): TRANSFER A-1 999999 on D-2 -> DECLINED INSUFFICIENT_FUNDS, STILL COUNTS IN HISTORY!
        {"session_id": s, "seq": 10, "type": "TRANSFER", "ts": "2026-12-10T22:25:00+06:00", "received_at": "2026-12-10T22:25:00+06:00",
         "customer": CUST_1, "account_id": "A-1", "amount": 999999, "rail": "NPSB", "device_id": "D-2", "geo": "Dhaka",
         "counterparty": {"account_id": "X-OTHER", "bank": "EBL", "name": "Other", "first_seen": None}},
    ]
    for ev in history_events:
        st_ev, b_ev, _ = await post_json(client, ev)
        SCORE.check_eq(st_ev, 200, f"Boss1 history seq={ev['seq']}")
        if ev["seq"] == 10:
            SCORE.check_eq(b_ev.get("reason_codes"), ["INSUFFICIENT_FUNDS"], "seq 10 declined INSUFFICIENT_FUNDS")

    # seq 11: Mid-night RULES_UPDATE introducing all 22 remaining features!
    st11, _, dt11 = await post_json(client, {
        "session_id": s, "seq": 11, "type": "RULES_UPDATE",
        "ts": "2026-12-10T22:26:00+06:00", "received_at": "2026-12-10T22:26:00+06:00",
        "rules": {
            "version": "F22-LIVE",
            "default": {"decision": "APPROVE", "reason": "NONE"},
            "rules": [
                {
                    "id": "R-CARD-WINS",
                    "priority": 10,
                    "enabled": True,
                    "text": "If the number of earlier card payments of the same card in the 5 minutes before this event is more than 99 and the number of earlier card payments of the same card in the 10 minutes before this event is more than 99 and the number of earlier card payments of the same card in the 15 minutes before this event is more than 99 and the largest amount among earlier MFS cash-outs of the same account in the 45 minutes before this event is more than 99999999, then decline it as card testing, and keep checking the rest.",
                },
                {
                    "id": "R-DEV-AUTH",
                    "priority": 20,
                    "enabled": True,
                    "text": "If the number of earlier transfers or MFS cash-outs of the same device whose amount is at least 10000 Taka in the 60 minutes before this event is more than 99 and the number of earlier failed logins of the same device in the 30 minutes before this event is more than 99 and the number of different devices used in earlier logins of the same customer in the 60 minutes before this event is more than 99 and the number of earlier failed logins of the same customer in the 25 minutes before this event is more than 99 and the number of earlier failed logins of the same customer in the 20 minutes before this event is more than 99, then decline it as an account takeover, and keep checking the rest.",
                },
                {
                    "id": "R-MINS-SINCE",
                    "priority": 30,
                    "enabled": True,
                    "text": 'If the method of the latest earlier password reset of the same customer is "NEVER" and the new device of the latest earlier device change of the same customer is "NEVER" and the full minutes since the latest earlier device change of the same customer is less than 0 and the full minutes since the latest earlier password reset of the same customer is less than 0 and the full minutes since the latest earlier failed login of the same customer is less than 0 and the full minutes since the latest earlier successful login of the same customer is less than 0, then decline it as an account takeover, and keep checking the rest.',
                },
                {
                    "id": "R-OUT-TOTALS",
                    "priority": 40,
                    "enabled": True,
                    "text": "If the full minutes since the latest earlier outgoing payment (transfers, MFS cash-outs, card payments or bill payments) of the same account is less than 0 and the number of earlier outgoing payments (transfers, MFS cash-outs, card payments or bill payments) of the same account in the 60 minutes before this event is more than 99 and the number of earlier outgoing payments (transfers, MFS cash-outs, card payments or bill payments) of the same account in the 10 minutes before this event is more than 99 and the sum of amounts of earlier outgoing payments (transfers, MFS cash-outs, card payments or bill payments) of the same account in the 15 minutes before this event is more than 999999999, then decline it as mule activity, and keep checking the rest.",
                },
                {
                    "id": "R-CUST-MULE",
                    "priority": 50,
                    "enabled": True,
                    "text": "If the sum of amounts of earlier transfers or logins of the same customer in the 60 minutes before this event is more than 999999999 and the number of different accounts sending transfers to this payee in the 15 minutes before this event including this event is more than 99 and the largest amount among earlier transfers of the same account in the 60 minutes before this event is more than 999999999, then decline it as mule activity, and don't check any further rules.",
                },
            ],
        },
    })
    SCORE.check_eq(st11, 200, f"Boss1 5-rule RULES_UPDATE compiled (latency={dt11:.2f}s)")

    # seq 12 (22:30:00): TRANSFER A-1 1000 on D-2 to X-MULE -> verifies all C-1/A-1/D-2/X-MULE features!
    _, b12, _ = await post_json(client, {
        "session_id": s, "seq": 12, "type": "TRANSFER",
        "ts": "2026-12-10T22:30:00+06:00", "received_at": "2026-12-10T22:30:00+06:00",
        "customer": CUST_1, "account_id": "A-1", "amount": 1000, "rail": "NPSB", "device_id": "D-2", "geo": "Dhaka",
        "counterparty": {"account_id": "X-MULE", "bank": "EBL", "name": "Mule", "first_seen": None},
    })
    f12 = b12.get("facts", {})
    expected_12 = {
        "f.card_cnt_5m": None,
        "f.card_count_10m": None,
        "f.card_txn_15m": None,
        "f.cash_max_45m": 12000,
        "f.cust_amt_60m": 1014999,     # seq 7 (15000) + seq 10 (999999), skips LOGINs, excludes MFS & CARD
        "f.dev_big_60m": 2,            # seq 7 (15000) + seq 10 (999999) on D-2; excludes seq 8 (5000)
        "f.dev_fail_30m": 1,           # seq 3 (22:05) on D-2
        "f.devices_60m": 2,            # D-1 (seq 2) + D-2 (seq 3)
        "f.failed_25m": 1,             # seq 3 at exact 22:05 boundary!
        "f.failed_logins_20m": 0,      # seq 3 at 22:05 is outside [22:10, 22:30]
        "f.last_reset_method": "CALL_CENTER",
        "f.new_device": "D-NEW",
        "f.mins_since_device_change": 20,  # 22:30 - 22:10
        "f.mins_since_reset": 18,          # 22:30 - 22:12
        "f.mins_since_fail": 25,           # 22:30 - 22:05 (failed login)
        "f.mins_since_login": 30,          # 22:30 - 22:00 (SUCCEEDED login only!)
        "f.mins_since_out": 5,             # 22:30 - 22:25 (declined seq 10 counts!)
        "f.out_cnt_60m": 4,                # seq 6, 7, 9, 10
        "f.out_count_10m": 2,              # seq 9 (22:22) + seq 10 (22:25)
        "f.out_sum_15m": 1027499,          # seq 6 (12000 @ exact 22:15) + 15000 + 500 + 999999
        "f.senders_15m": 2,                # A-1 (seq 7, 12) + A-2 (seq 8)
        "f.tr_max_60m": 999999,            # declined seq 10 counts!
    }
    for k, v in expected_12.items():
        SCORE.check_eq(f12.get(k), v, f"Boss1 seq 12 {k}")

    # seq 13 (22:31:00): TRANSFER A-3 1000 to X-MULE -> proves f.senders_15m includes current event (=3) & empty nulls
    _, b13, _ = await post_json(client, {
        "session_id": s, "seq": 13, "type": "TRANSFER",
        "ts": "2026-12-10T22:31:00+06:00", "received_at": "2026-12-10T22:31:00+06:00",
        "customer": CUST_3, "account_id": "A-3", "amount": 1000, "rail": "NPSB", "device_id": "D-3", "geo": "Chittagong",
        "counterparty": {"account_id": "X-MULE", "bank": "EBL", "name": "Mule", "first_seen": None},
    })
    f13 = b13.get("facts", {})
    SCORE.check_eq(f13.get("f.senders_15m"), 3, "Boss1 seq 13 f.senders_15m includes current A-3 -> 3")
    SCORE.check_eq(f13.get("f.tr_max_60m"), None, "Boss1 seq 13 f.tr_max_60m null when empty")
    SCORE.check_eq(f13.get("f.cash_max_45m"), None, "Boss1 seq 13 f.cash_max_45m null when empty")
    SCORE.check_eq(f13.get("f.mins_since_out"), None, "Boss1 seq 13 f.mins_since_out null when empty")
    SCORE.check_eq(f13.get("f.last_reset_method"), None, "Boss1 seq 13 f.last_reset_method null when empty")

    # seq 14 (22:32:00): CARD_TXN A-1 250 on CARD-1 -> exact 10m boundary from seq 9 (22:22:00)!
    _, b14, _ = await post_json(client, {
        "session_id": s, "seq": 14, "type": "CARD_TXN",
        "ts": "2026-12-10T22:32:00+06:00", "received_at": "2026-12-10T22:32:00+06:00",
        "customer": CUST_1, "account_id": "A-1", "amount": 250, "card_id": "CARD-1",
        "merchant": {"id": "M-1", "category": "GROCERY", "country": "BD"}, "entry_mode": "ONLINE",
    })
    f14 = b14.get("facts", {})
    SCORE.check_eq(f14.get("f.card_cnt_5m"), 0, "Boss1 seq 14 f.card_cnt_5m=0")
    SCORE.check_eq(f14.get("f.card_count_10m"), 1, "Boss1 seq 14 f.card_count_10m=1 (exact 22:22 boundary)")
    SCORE.check_eq(f14.get("f.card_txn_15m"), 1, "Boss1 seq 14 f.card_txn_15m=1")
    SCORE.check_eq(f14.get("f.dev_big_60m"), None, "Boss1 seq 14 f.dev_big_60m null on CARD_TXN (no device_id)")
    SCORE.check_eq(f14.get("f.senders_15m"), None, "Boss1 seq 14 f.senders_15m null on CARD_TXN (no counterparty)")


# ==============================================================================
# BOSS 2: 5-LEVEL NESTING, OUTCOME-FIRST, APPROVE+STOP, DEFAULT=HOLD+0 CAP
# ==============================================================================
async def boss_2_deep_ast_and_defaults(client: httpx.AsyncClient):
    print("\n[Boss 2/5] 5-Level Nested AST, Outcome-First, Plain Enums, APPROVE+stop, Default=HOLD & 0 Cap...")
    s = sid("AST5")

    st, _, dt = await post_json(client, {
        "session_id": s, "seq": 1, "type": "SESSION_START",
        "ts": "2026-12-10T22:00:00+06:00", "received_at": "2026-12-10T22:00:00+06:00",
        "config": {
            "night_start": "2026-12-10T22:00:00+06:00",
            "night_end": "2026-12-11T04:00:00+06:00",
            "hold_capacity_per_hour": 0,  # Forces default=HOLD into HOLD_CAPACITY_EXCEEDED!
            "gap_timeout_ms": 1500,
            "accounts": [
                {"account_id": "A-1", "customer_id": "C-1", "balance": 50000},
                {"account_id": "A-2", "customer_id": "C-2", "balance": 50000},
            ],
            "rules": {
                "version": "AST-1",
                "default": {"decision": "HOLD", "reason": "DORMANT_REACTIVATION"},
                "rules": [
                    {
                        "id": "R-VIP-APPROVE",
                        "priority": 5,
                        "enabled": True,
                        "text": "Approve it with no fraud reason when all of an empty list of conditions are met, which is always true, and the amount is less than 100 Taka. Once that matches, don't check any further rules.",
                    },
                    {
                        "id": "R-DEEP-5",
                        "priority": 10,
                        "enabled": True,
                        "text": "Decline it as an account takeover when two things hold: the customer is aged 60 or more, and either the card entry mode is online or it is not the case that both the transfer rail is NPSB and either the amount is less than 100 Taka or the transfer memo is missing or null. Don't check any further rules.",
                    },
                    {
                        "id": "R-EMPTY-ANY",
                        "priority": 15,
                        "enabled": True,
                        "text": "If any one of an empty list of conditions is met, which is never true, then decline it as card testing, and don't check any further rules.",
                    },
                    {
                        "id": "R-NEQ-MISSING",
                        "priority": 20,
                        "enabled": True,
                        "text": 'If the transfer memo is not equal to "safe", then decline it as a social engineering scam, and don\'t check any further rules.',
                    },
                    {
                        "id": "R-MIXED-IN",
                        "priority": 25,
                        "enabled": True,
                        "text": 'If the amount is one of these: "500", true, then decline it as card testing, and don\'t check any further rules.',
                    },
                ],
            },
        },
    })
    SCORE.check_eq(st, 200, f"Boss2 5-level AST SESSION_START compiled (latency={dt:.2f}s)")

    # seq 2: C-2 (60+) amount=50 -> hits R-VIP-APPROVE (stop:true) and STOPS before R-DEEP-5!
    _, b2, _ = await post_json(client, {
        "session_id": s, "seq": 2, "type": "TRANSFER",
        "ts": "2026-12-10T22:01:00+06:00", "received_at": "2026-12-10T22:01:00+06:00",
        "customer": CUST_2, "account_id": "A-2", "amount": 50, "rail": "NPSB", "device_id": "D-2", "geo": "Rajshahi",
        "counterparty": {"account_id": "X-1", "bank": "EBL", "name": "T", "first_seen": None}, "memo": "hi",
    })
    SCORE.check_eq((b2.get("decision"), b2.get("reason_codes"), b2.get("matched_rules")), ("APPROVE", ["NONE"], ["R-VIP-APPROVE"]), "Boss2 APPROVE + stop:true blocks later DECLINE")

    # seq 3: C-2 (60+) amount=500, NPSB, memo="" (PRESENT, not missing!) -> R-DEEP-5 evaluates TRUE!
    _, b3, _ = await post_json(client, {
        "session_id": s, "seq": 3, "type": "TRANSFER",
        "ts": "2026-12-10T22:02:00+06:00", "received_at": "2026-12-10T22:02:00+06:00",
        "customer": CUST_2, "account_id": "A-2", "amount": 500, "rail": "NPSB", "device_id": "D-2", "geo": "Rajshahi",
        "counterparty": {"account_id": "X-1", "bank": "EBL", "name": "T", "first_seen": None}, "memo": "",
    })
    SCORE.check_eq((b3.get("decision"), b3.get("matched_rules")), ("DECLINE", ["R-DEEP-5"]), "Boss2 5-level AST + memo='' is NOT missing")

    # seq 4: C-2 (60+) amount=500, NPSB, memo=None -> R-DEEP-5 FALSE, R-NEQ-MISSING FALSE (missing!), R-MIXED-IN FALSE -> default HOLD -> HOLD_CAPACITY_EXCEEDED -> APPROVE!
    _, b4, _ = await post_json(client, {
        "session_id": s, "seq": 4, "type": "TRANSFER",
        "ts": "2026-12-10T22:03:00+06:00", "received_at": "2026-12-10T22:03:00+06:00",
        "customer": CUST_2, "account_id": "A-2", "amount": 500, "rail": "NPSB", "device_id": "D-2", "geo": "Rajshahi",
        "counterparty": {"account_id": "X-1", "bank": "EBL", "name": "T", "first_seen": None},
    })
    SCORE.check_eq((b4.get("decision"), b4.get("reason_codes"), b4.get("matched_rules"), b4.get("balance_after")), ("APPROVE", ["HOLD_CAPACITY_EXCEEDED"], [], 49450), "Boss2 missing memo + default=HOLD + 0 cap -> HOLD_CAPACITY_EXCEEDED")

    # seq 5: C-1 (26-35) amount=500, memo="risky" -> matches R-NEQ-MISSING
    _, b5, _ = await post_json(client, {
        "session_id": s, "seq": 5, "type": "TRANSFER",
        "ts": "2026-12-10T22:04:00+06:00", "received_at": "2026-12-10T22:04:00+06:00",
        "customer": CUST_1, "account_id": "A-1", "amount": 500, "rail": "NPSB", "device_id": "D-1", "geo": "Dhaka",
        "counterparty": {"account_id": "X-1", "bank": "EBL", "name": "T", "first_seen": None}, "memo": "risky",
    })
    SCORE.check_eq((b5.get("decision"), b5.get("matched_rules")), ("DECLINE", ["R-NEQ-MISSING"]), "Boss2 neq on present string matches")

    # seq 6: C-2 (60+) CARD_TXN ONLINE amount=500 -> matches R-DEEP-5 via entry_mode=="ONLINE"
    _, b6, _ = await post_json(client, {
        "session_id": s, "seq": 6, "type": "CARD_TXN",
        "ts": "2026-12-10T22:05:00+06:00", "received_at": "2026-12-10T22:05:00+06:00",
        "customer": CUST_2, "account_id": "A-2", "amount": 500, "card_id": "CARD-9",
        "merchant": {"id": "M-1", "category": "ELECTRONICS", "country": "BD"}, "entry_mode": "ONLINE",
    })
    SCORE.check_eq((b6.get("decision"), b6.get("matched_rules")), ("DECLINE", ["R-DEEP-5"]), "Boss2 plain-English ONLINE enum in R-DEEP-5")


# ==============================================================================
# BOSS 3: INTERNAL TRANSFER FROZEN CREDIT & VERDICT TORTURE
# ==============================================================================
async def boss_3_internal_and_verdicts(client: httpx.AsyncClient):
    print("\n[Boss 3/5] Frozen Receiver INTERNAL Credit + Repeat/Conflicting Analyst Verdicts...")
    s = sid("INTV")

    await post_json(client, {
        "session_id": s, "seq": 1, "type": "SESSION_START",
        "ts": "2026-12-10T22:00:00+06:00", "received_at": "2026-12-10T22:00:00+06:00",
        "config": {
            "night_start": "2026-12-10T22:00:00+06:00",
            "night_end": "2026-12-11T04:00:00+06:00",
            "hold_capacity_per_hour": 5,
            "gap_timeout_ms": 1500,
            "accounts": [
                {"account_id": "A-1", "customer_id": "C-1", "balance": 50000},
                {"account_id": "A-2", "customer_id": "C-2", "balance": 1000},
            ],
            "rules": {
                "version": "IV-1",
                "default": {"decision": "APPROVE", "reason": "NONE"},
                "rules": [
                    {
                        "id": "R-FREEZE-C2",
                        "priority": 5,
                        "enabled": True,
                        "text": "If the customer is an elderly customer and the amount is 100 Taka or more, then decline it as card testing, freeze the account, and don't check any further rules.",
                    },
                    {
                        "id": "R-HOLD-INT",
                        "priority": 10,
                        "enabled": True,
                        "text": "If the transfer rail is INTERNAL and the amount is 6000 Taka or more, then hold it for the analysts as mule activity, and don't check any further rules.",
                    },
                    {
                        "id": "R-CP-FRAUD",
                        "priority": 20,
                        "enabled": True,
                        "text": "If the payee has been confirmed as a fraudster by the bank's analysts, then decline it as an account takeover, and don't check any further rules.",
                    },
                ],
            },
        },
    })

    # seq 2: Freeze A-2 (A-2 balance=1000)
    _, b2, _ = await post_json(client, {
        "session_id": s, "seq": 2, "type": "BILL_PAY",
        "ts": "2026-12-10T22:01:00+06:00", "received_at": "2026-12-10T22:01:00+06:00",
        "customer": CUST_2, "account_id": "A-2", "amount": 100, "biller_category": "GAS",
    })
    SCORE.check_eq(b2.get("actions"), [{"type": "FREEZE", "account_id": "A-2"}], "Boss3 A-2 frozen")

    # seq 3: Approved INTERNAL 4000 A-1 -> frozen A-2 (A-1=46000, A-2=5000)
    _, b3, _ = await post_json(client, {
        "session_id": s, "seq": 3, "type": "TRANSFER",
        "ts": "2026-12-10T22:02:00+06:00", "received_at": "2026-12-10T22:02:00+06:00",
        "customer": CUST_1, "account_id": "A-1", "amount": 4000, "rail": "INTERNAL", "device_id": "D-1", "geo": "Dhaka",
        "counterparty": {"account_id": "A-2", "bank": "Byte City Bank", "name": "C2", "first_seen": None},
    })
    SCORE.check_eq((b3.get("decision"), b3.get("balance_after")), ("APPROVE", 46000), "Boss3 INTERNAL to frozen A-2 approved")

    # seq 4: Probe A-2 balance with +1 REMITTANCE_IN -> MUST be 5001!
    _, b4, _ = await post_json(client, {
        "session_id": s, "seq": 4, "type": "REMITTANCE_IN",
        "ts": "2026-12-10T22:03:00+06:00", "received_at": "2026-12-10T22:03:00+06:00",
        "customer": CUST_2, "account_id": "A-2", "amount": 1, "source_country": "UK",
    })
    SCORE.check_eq(b4.get("balance_after"), 5001, "Boss3 frozen A-2 actually credited +4000 from INTERNAL transfer")

    # seq 5: Held INTERNAL 6000 A-1 -> A-2 (A-1=40000, A-2 still 5001)
    _, b5, _ = await post_json(client, {
        "session_id": s, "seq": 5, "type": "TRANSFER",
        "ts": "2026-12-10T22:04:00+06:00", "received_at": "2026-12-10T22:04:00+06:00",
        "customer": CUST_1, "account_id": "A-1", "amount": 6000, "rail": "INTERNAL", "device_id": "D-1", "geo": "Dhaka",
        "counterparty": {"account_id": "A-2", "bank": "Byte City Bank", "name": "C2", "first_seen": None},
    })
    SCORE.check_eq((b5.get("decision"), b5.get("balance_after")), ("HOLD", 40000), "Boss3 INTERNAL HOLD")

    # seq 6: Probe A-2 balance -> MUST be 5002 (not 11002!)
    _, b6, _ = await post_json(client, {
        "session_id": s, "seq": 6, "type": "REMITTANCE_IN",
        "ts": "2026-12-10T22:05:00+06:00", "received_at": "2026-12-10T22:05:00+06:00",
        "customer": CUST_2, "account_id": "A-2", "amount": 1, "source_country": "UK",
    })
    SCORE.check_eq(b6.get("balance_after"), 5002, "Boss3 held INTERNAL did not pre-credit A-2")

    # seq 7: LEGIT verdict on ref_seq=5 (credits A-2 +6000 -> 11002), then REPLAY seq 7, then NEW seq 8 LEGIT!
    v7 = {"session_id": s, "seq": 7, "type": "ANALYST_VERDICT", "ts": "2026-12-10T22:06:00+06:00", "received_at": "2026-12-10T22:06:00+06:00", "ref_seq": 5, "verdict": "LEGIT"}
    await post_json(client, v7)
    await post_json(client, v7)  # exact duplicate!
    await post_json(client, {"session_id": s, "seq": 8, "type": "ANALYST_VERDICT", "ts": "2026-12-10T22:07:00+06:00", "received_at": "2026-12-10T22:07:00+06:00", "ref_seq": 5, "verdict": "LEGIT"})

    # seq 9: Probe A-2 balance -> MUST be 11003 (credited ONCE, not 2x or 3x!)
    _, b9, _ = await post_json(client, {
        "session_id": s, "seq": 9, "type": "REMITTANCE_IN",
        "ts": "2026-12-10T22:08:00+06:00", "received_at": "2026-12-10T22:08:00+06:00",
        "customer": CUST_2, "account_id": "A-2", "amount": 1, "source_country": "UK",
    })
    SCORE.check_eq(b9.get("balance_after"), 11003, "Boss3 LEGIT verdict credited A-2 exactly once")

    # seq 10: Conflicting FRAUD verdict on already-resolved ref_seq=5 -> NO money change, DOES mark A-2 confirmed_fraud!
    await post_json(client, {"session_id": s, "seq": 10, "type": "ANALYST_VERDICT", "ts": "2026-12-10T22:09:00+06:00", "received_at": "2026-12-10T22:09:00+06:00", "ref_seq": 5, "verdict": "FRAUD"})

    # seq 11: Probe A-2 -> still 11004 (no clawback!)
    _, b11, _ = await post_json(client, {
        "session_id": s, "seq": 11, "type": "REMITTANCE_IN",
        "ts": "2026-12-10T22:10:00+06:00", "received_at": "2026-12-10T22:10:00+06:00",
        "customer": CUST_2, "account_id": "A-2", "amount": 1, "source_country": "UK",
    })
    SCORE.check_eq(b11.get("balance_after"), 11004, "Boss3 post-LEGIT FRAUD verdict does not claw back A-2")

    # seq 12: A-1 -> A-2 500 -> DECLINE by R-CP-FRAUD, A-1 balance STILL 40000 (not refunded to 46000!)
    _, b12, _ = await post_json(client, {
        "session_id": s, "seq": 12, "type": "TRANSFER",
        "ts": "2026-12-10T22:11:00+06:00", "received_at": "2026-12-10T22:11:00+06:00",
        "customer": CUST_1, "account_id": "A-1", "amount": 500, "rail": "INTERNAL", "device_id": "D-1", "geo": "Dhaka",
        "counterparty": {"account_id": "A-2", "bank": "Byte City Bank", "name": "C2", "first_seen": None},
    })
    SCORE.check_eq((b12.get("decision"), b12.get("matched_rules"), b12.get("balance_after")), ("DECLINE", ["R-CP-FRAUD"], 40000), "Boss3 post-LEGIT FRAUD sets confirmed_fraud without refunding A-1")

    # seq 13 & 14: Verdicts on non-money seq 1 and nonexistent seq 999 -> 200 ACK no-op
    st13, _, _ = await post_json(client, {"session_id": s, "seq": 13, "type": "ANALYST_VERDICT", "ts": "2026-12-10T22:12:00+06:00", "received_at": "2026-12-10T22:12:00+06:00", "ref_seq": 1, "verdict": "FRAUD"})
    st14, _, _ = await post_json(client, {"session_id": s, "seq": 14, "type": "ANALYST_VERDICT", "ts": "2026-12-10T22:13:00+06:00", "received_at": "2026-12-10T22:13:00+06:00", "ref_seq": 999, "verdict": "LEGIT"})
    SCORE.check_eq((st13, st14), (200, 200), "Boss3 invalid ref_seq verdicts return 200 ACK")


# ==============================================================================
# BOSS 4: MULTI-WAVE OOO + DUP CREDIT + DUAL-WAITER GAP + DUP HOLD CAPACITY
# ==============================================================================
async def boss_4_ooo_dups_and_hold_cap(client: httpx.AsyncClient):
    print("\n[Boss 4/5] Scrambled Dup Credit + Dual-Waiter Gap Unblock + Dup HOLD Capacity...")
    s = sid("OOODUP")

    await post_json(client, {
        "session_id": s, "seq": 1, "type": "SESSION_START",
        "ts": "2026-12-10T22:00:00+06:00", "received_at": "2026-12-10T22:00:00+06:00",
        "config": {
            "night_start": "2026-12-10T22:00:00+06:00",
            "night_end": "2026-12-11T04:00:00+06:00",
            "hold_capacity_per_hour": 5,
            "gap_timeout_ms": 1500,
            "accounts": [{"account_id": "A-1", "customer_id": "C-1", "balance": 0}],
            "rules": {"version": "OD-1", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": []},
        },
    })

    async def delayed(delay_s: float, payload: dict):
        await asyncio.sleep(delay_s)
        return await post_json(client, payload)

    p2 = {"session_id": s, "seq": 2, "type": "SALARY_CREDIT", "ts": "2026-12-10T22:01:00+06:00", "received_at": "2026-12-10T22:01:00+06:00", "customer": CUST_1, "account_id": "A-1", "amount": 10000, "source": "Corp"}
    p3 = {"session_id": s, "seq": 3, "type": "BILL_PAY", "ts": "2026-12-10T22:02:00+06:00", "received_at": "2026-12-10T22:02:00+06:00", "customer": CUST_1, "account_id": "A-1", "amount": 8000, "biller_category": "GAS"}
    p4 = {"session_id": s, "seq": 4, "type": "BILL_PAY", "ts": "2026-12-10T22:03:00+06:00", "received_at": "2026-12-10T22:03:00+06:00", "customer": CUST_1, "account_id": "A-1", "amount": 8000, "biller_category": "GAS"}

    # Send [4, 3, 2, 2(dup)] scrambled!
    r4, r3, r2a, r2b = await asyncio.gather(
        delayed(0.00, p4),
        delayed(0.03, p3),
        delayed(0.06, p2),
        delayed(0.09, p2),
    )
    SCORE.check_eq(r2a[1].get("balance_after"), 10000, "Boss4 seq 2 first credit=10000")
    SCORE.check_eq(r2b[1], r2a[1], "Boss4 concurrent dup seq 2 identical response")
    SCORE.check_eq((r3[1].get("decision"), r3[1].get("balance_after")), ("APPROVE", 2000), "Boss4 seq 3 approves after seq 2")
    SCORE.check_eq((r4[1].get("decision"), r4[1].get("reason_codes"), r4[1].get("balance_after")), ("DECLINE", ["INSUFFICIENT_FUNDS"], 2000), "Boss4 seq 4 INSUFFICIENT_FUNDS (proves seq 2 did NOT double-credit)")

    # Drop seq 5, send BOTH seq 6 and seq 7 concurrently -> both unblock together after ONE 1.5s timeout!
    p6 = {"session_id": s, "seq": 6, "type": "BILL_PAY", "ts": "2026-12-10T22:05:00+06:00", "received_at": "2026-12-10T22:05:00+06:00", "customer": CUST_1, "account_id": "A-1", "amount": 1000, "biller_category": "GAS"}
    p7 = {"session_id": s, "seq": 7, "type": "BILL_PAY", "ts": "2026-12-10T22:06:00+06:00", "received_at": "2026-12-10T22:06:00+06:00", "customer": CUST_1, "account_id": "A-1", "amount": 1500, "biller_category": "GAS"}

    r6, r7 = await asyncio.gather(delayed(0.00, p6), delayed(0.05, p7))
    SCORE.check_eq((r6[1].get("decision"), r6[1].get("balance_after")), ("APPROVE", 1000), "Boss4 dual-waiter seq 6 APPROVE")
    SCORE.check_eq((r7[1].get("decision"), r7[1].get("reason_codes"), r7[1].get("balance_after")), ("DECLINE", ["INSUFFICIENT_FUNDS"], 1000), "Boss4 dual-waiter seq 7 INSUFFICIENT_FUNDS in strict order")
    SCORE.check(r7[2] < 3.5, "Boss4 dual-waiter seq 7 did not re-wait a second gap timeout", f"took {r7[2]:.2f}s")

    # Late seq 5 -> 409 STALE_SEQ
    st5, b5, _ = await post_json(client, {"session_id": s, "seq": 5, "type": "SIM_SWAP", "ts": "2026-12-10T22:04:00+06:00", "received_at": "2026-12-10T22:10:00+06:00", "customer": CUST_1})
    SCORE.check_eq((st5, b5), (409, {"error": "STALE_SEQ"}), "Boss4 late seq 5 is STALE_SEQ")

    # Duplicate HOLD must NOT consume extra hold_capacity_per_hour!
    s_hc = sid("HCDUP")
    await post_json(client, {
        "session_id": s_hc, "seq": 1, "type": "SESSION_START",
        "ts": "2026-12-10T22:00:00+06:00", "received_at": "2026-12-10T22:00:00+06:00",
        "config": {
            "night_start": "2026-12-10T22:00:00+06:00",
            "night_end": "2026-12-11T04:00:00+06:00",
            "hold_capacity_per_hour": 2,
            "gap_timeout_ms": 1500,
            "accounts": [{"account_id": "A-1", "customer_id": "C-1", "balance": 50000}],
            "rules": {
                "version": "HC-1",
                "default": {"decision": "APPROVE", "reason": "NONE"},
                "rules": [{
                    "id": "R-HOLD-1K", "priority": 10, "enabled": True,
                    "text": "If the amount is 1000 Taka or more, then hold it for the analysts as mule activity, and don't check any further rules.",
                }],
            },
        },
    })
    h2 = {"session_id": s_hc, "seq": 2, "type": "BILL_PAY", "ts": "2026-12-10T22:01:00+06:00", "received_at": "2026-12-10T22:01:00+06:00", "customer": CUST_1, "account_id": "A-1", "amount": 1000, "biller_category": "GAS"}
    _, bh2, _ = await post_json(client, h2)
    for _ in range(3):
        _, bh2_dup, _ = await post_json(client, h2)
        SCORE.check_eq(bh2_dup, bh2, "Boss4 dup HOLD exact replay")
    _, bh3, _ = await post_json(client, {**h2, "seq": 3, "ts": "2026-12-10T22:02:00+06:00", "received_at": "2026-12-10T22:02:00+06:00"})
    _, bh4, _ = await post_json(client, {**h2, "seq": 4, "ts": "2026-12-10T22:03:00+06:00", "received_at": "2026-12-10T22:03:00+06:00"})
    SCORE.check_eq(bh3.get("decision"), "HOLD", "Boss4 seq 3 gets 2nd capacity slot (dup seq 2 did not eat capacity)")
    SCORE.check_eq((bh4.get("decision"), bh4.get("reason_codes")), ("APPROVE", ["HOLD_CAPACITY_EXCEEDED"]), "Boss4 seq 4 hits HOLD_CAPACITY_EXCEEDED")


# ==============================================================================
# BOSS 5: 60-REQUEST, 5-SESSION INTERLEAVED CHAOS STORM
# ==============================================================================
async def boss_5_60req_chaos_storm(client: httpx.AsyncClient):
    print("\n[Boss 5/5] 60-Request, 5-Session Interleaved Chaos Storm (Freezes + Hold Cap + Overdraft Guards)...")
    configs = [
        (sid("ST0"), 3000, 5, []),
        (sid("ST1"), 5000, 5, []),
        (sid("ST2"), 10000, 5, [{
            "id": "R-FRZ", "priority": 10, "enabled": True,
            "text": "If the amount is 1000 Taka or more, then decline it as card testing, freeze the account, and don't check any further rules.",
        }]),
        (sid("ST3"), 10000, 4, [{
            "id": "R-HLD", "priority": 10, "enabled": True,
            "text": "If the amount is 1000 Taka or more, then hold it for the analysts as mule activity, and don't check any further rules.",
        }]),
        (sid("ST4"), 7000, 5, []),
    ]

    await asyncio.gather(*(
        post_json(client, {
            "session_id": s_id, "seq": 1, "type": "SESSION_START",
            "ts": "2026-12-10T22:00:00+06:00", "received_at": "2026-12-10T22:00:00+06:00",
            "config": {
                "night_start": "2026-12-10T22:00:00+06:00",
                "night_end": "2026-12-11T04:00:00+06:00",
                "hold_capacity_per_hour": hcap,
                "gap_timeout_ms": 1500,
                "accounts": [{"account_id": "A-1", "customer_id": "C-1", "balance": bal}],
                "rules": {"version": "ST-1", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": rules},
            },
        })
        for s_id, bal, hcap, rules in configs
    ))

    # Build 60 requests (12 per session) and shuffle their launch order!
    reqs = []
    for s_id, _, _, _ in configs:
        for seq in range(2, 14):
            reqs.append((s_id, seq, {
                "session_id": s_id, "seq": seq, "type": "BILL_PAY",
                "ts": f"2026-12-10T22:01:{seq:02d}+06:00", "received_at": "2026-12-10T22:01:59+06:00",
                "customer": CUST_1, "account_id": "A-1", "amount": 1000, "biller_category": "ELECTRICITY",
            }))
    rng = random.Random(42)
    rng.shuffle(reqs)

    raw_results = await asyncio.gather(*(post_json(client, payload) for _, _, payload in reqs))
    by_session: dict[str, dict[int, dict]] = {s_id: {} for s_id, _, _, _ in configs}
    for (s_id, seq, _), (st, body, _) in zip(reqs, raw_results):
        SCORE.check_eq(st, 200, f"Boss5 {s_id} seq={seq} HTTP 200")
        by_session[s_id][seq] = body

    # Verify ST0 (3 approve, 9 insuff), ST1 (5 approve, 7 insuff), ST4 (7 approve, 5 insuff)
    for idx, expected_ok in ((0, 3), (1, 5), (4, 7)):
        s_id = configs[idx][0]
        res = [by_session[s_id][q] for q in range(2, 14)]
        ok = sum(1 for b in res if b.get("decision") == "APPROVE")
        ins = sum(1 for b in res if b.get("reason_codes") == ["INSUFFICIENT_FUNDS"])
        SCORE.check_eq((ok, ins, res[-1].get("balance_after")), (expected_ok, 12 - expected_ok, 0), f"Boss5 {s_id} exact ledger & zero overdrafts")

    # Verify ST2 (seq 2 freezes, seq 3..13 all ACCOUNT_FROZEN, balance stays 10000)
    st2 = [by_session[configs[2][0]][q] for q in range(2, 14)]
    SCORE.check_eq(st2[0].get("actions"), [{"type": "FREEZE", "account_id": "A-1"}], "Boss5 ST2 seq 2 freezes A-1")
    frozen_cnt = sum(1 for b in st2[1:] if b.get("reason_codes") == ["ACCOUNT_FROZEN"] and b.get("matched_rules") == [])
    SCORE.check_eq((frozen_cnt, st2[-1].get("balance_after")), (11, 10000), "Boss5 ST2 seq 3..13 all ACCOUNT_FROZEN")

    # Verify ST3 (4 HOLD, 6 HOLD_CAPACITY_EXCEEDED APPROVE, 2 INSUFFICIENT_FUNDS, final balance 0)
    st3 = [by_session[configs[3][0]][q] for q in range(2, 14)]
    holds = sum(1 for b in st3 if b.get("decision") == "HOLD")
    hce = sum(1 for b in st3 if b.get("decision") == "APPROVE" and b.get("reason_codes") == ["HOLD_CAPACITY_EXCEEDED"])
    ins3 = sum(1 for b in st3 if b.get("reason_codes") == ["INSUFFICIENT_FUNDS"])
    SCORE.check_eq((holds, hce, ins3, st3[-1].get("balance_after")), (4, 6, 2, 0), "Boss5 ST3 exact 4 HOLD + 6 HCE + 2 INSUFF")


async def main():
    limits = httpx.Limits(max_connections=120, max_keepalive_connections=60)
    timeout = httpx.Timeout(connect=5.0, read=12.0, write=5.0, pool=5.0)
    async with httpx.AsyncClient(limits=limits, timeout=timeout) as client:
        r = await client.get(f"{BASE_URL}/health")
        SCORE.check_eq((r.status_code, r.json()), (200, {"status": "ok"}), "GET /health")
        await boss_1_remaining_22_features(client)
        await boss_2_deep_ast_and_defaults(client)
        await boss_3_internal_and_verdicts(client)
        await boss_4_ooo_dups_and_hold_cap(client)
        await boss_5_60req_chaos_storm(client)
    SCORE.report()
    sys.exit(1 if SCORE.failures else 0)


if __name__ == "__main__":
    asyncio.run(main())
