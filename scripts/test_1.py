"""Adversarial challenge test suite treating a live server as a remote submission.

Uses zero Night-0 / default values and keeps LLM ruleset calls to just 3 total
so it thoroughly stress-tests every edge case without burning API quota.
"""

from __future__ import annotations

import json
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import requests


class Checker:
    def __init__(self) -> None:
        self.passed = 0
        self.failed = 0
        self.errors: list[str] = []
        self.max_lat = 0.0

    def eq(self, label: str, actual: Any, expected: Any) -> None:
        if actual == expected and type(actual) is type(expected):
            self.passed += 1
        elif isinstance(actual, (list, dict)) and actual == expected:
            # Recursive strict bool-vs-int check
            if json.dumps(actual, sort_keys=True) == json.dumps(expected, sort_keys=True):
                self.passed += 1
                return
            self.failed += 1
            self.errors.append(f"{label}: type mismatch {actual!r} != {expected!r}")
        else:
            self.failed += 1
            self.errors.append(f"{label}: got {actual!r}, expected {expected!r}")

    def true(self, label: str, cond: bool) -> None:
        if cond:
            self.passed += 1
        else:
            self.failed += 1
            self.errors.append(f"{label}: condition was False")


def send(base_url: str, ev: Any, ck: Checker, raw: bytes | None = None) -> tuple[int, dict, float]:
    t0 = time.monotonic()
    if raw is not None:
        r = requests.post(
            f"{base_url}/decide",
            data=raw,
            headers={"Content-Type": "application/json"},
            timeout=8.5,
        )
    else:
        r = requests.post(f"{base_url}/decide", json=ev, timeout=8.5)
    dt = time.monotonic() - t0
    if dt > ck.max_lat:
        ck.max_lat = dt
    ck.true(f"latency < 8s ({dt:.2f}s)", dt < 8.0)
    return r.status_code, r.json(), dt


def mk_cust(cid: str, avg: int, home: str, seg: str = "BUSINESS", age: str = "36-45") -> dict:
    return {
        "id": cid,
        "segment": seg,
        "age_band": age,
        "account_age_days": 910,
        "last_active_days": 14,
        "avg_monthly_out": avg,
        "home_geo": home,
    }


def challenge_night_1_rules_features_and_ledger(base_url: str, run_id: str, ck: Checker) -> None:
    """Tests 5-level nesting, tie-break, stop/continue, non-table window, 64-bit int, boundaries, verdicts."""
    sid = f"CH-N1-{run_id}"
    start = {
        "session_id": sid,
        "seq": 1,
        "type": "SESSION_START",
        "ts": "2026-12-10T23:40:00+06:00",
        "received_at": "2026-12-10T23:40:00+06:00",
        "config": {
            "night_start": "2026-12-10T23:40:00+06:00",
            "night_end": "2026-12-11T05:00:00+06:00",
            "hold_capacity_per_hour": 1,
            "gap_timeout_ms": 1500,
            "accounts": [
                {"account_id": "A-701", "customer_id": "C-701", "balance": 6000000000},
                {"account_id": "A-702", "customer_id": "C-702", "balance": 45000},
            ],
            "rules": {
                "version": "CH-R1",
                "default": {"decision": "APPROVE", "reason": "NONE"},
                "rules": [
                    {
                        "id": "Z-DISABLED",
                        "priority": 1,
                        "enabled": False,
                        "text": "If the number of earlier failed logins of the same device in the 30 minutes before this event is 1 or more, decline it as card testing, and don't check any further rules.",
                    },
                    {
                        "id": "R-TIE-B",
                        "priority": 50,
                        "enabled": True,
                        "text": 'If both the transfer rail is equal to "RTGS" and it is not the case that the memo is missing or null, hold it for the analysts as mule activity, and keep checking the rest.',
                    },
                    {
                        "id": "R-TIE-A",
                        "priority": 50,
                        "enabled": True,
                        "text": 'If the customer\'s age band is one of these: "36-45", "46-59" and the amount is more than 100000 Taka, hold it for the analysts as a dormant reactivation, and keep checking the rest.',
                    },
                    {
                        "id": "R-UNKNOWN-WIN",
                        "priority": 60,
                        "enabled": True,
                        "text": "If the account has sent 1 or more outgoing payments (transfers, MFS cash-outs, card payments or bill payments) in the 7 minutes before this one, decline it as an account takeover, and don't check any further rules.",
                    },
                    {
                        "id": "R-DEEP-NEST",
                        "priority": 70,
                        "enabled": True,
                        "text": 'Decline it as card testing and freeze the account when three things come together: the amount is at least 5000000000 Taka, either the merchant\'s country is none of these: "BD" or it is not the case that the card\'s largest payment in the 30 minutes before this event is less than 500, and the number of earlier outgoing payments (transfers, MFS cash-outs, card payments or bill payments) from the same account in the 15 minutes before this one is 1 or more. Once that matches, don\'t check any further rules.',
                    },
                    {
                        "id": "R-SKIPPED-ENABLED",
                        "priority": 80,
                        "enabled": True,
                        "text": 'If the amount equals the string "7000" or the largest MFS cash-out of the same account in the 45 minutes before this event is 999999 or more, approve it with no fraud reason, and keep checking the rest.',
                    },
                ],
            },
        },
    }
    st, _, _ = send(base_url, start, ck)
    ck.eq("N1 start", st, 200)

    # seq 2: BENEFICIARY_ADD at 23:41:00 -> sets up mins_since_beneficiary_add
    st, _, _ = send(base_url, {
        "session_id": sid, "seq": 2, "type": "BENEFICIARY_ADD",
        "ts": "2026-12-10T23:41:00+06:00", "received_at": "2026-12-10T23:41:01+06:00",
        "customer": mk_cust("C-701", avg=0, home="Khulna"),
        "beneficiary": {"account_id": "X-900", "bank": "BRAC", "name": "Vendor"},
    }, ck)
    ck.eq("N1 seq=2 ack", st, 200)

    # seq 3: LOGIN (no amount) at 23:42:00
    st, _, _ = send(base_url, {
        "session_id": sid, "seq": 3, "type": "LOGIN",
        "ts": "2026-12-10T23:42:00+06:00", "received_at": "2026-12-10T23:42:00+06:00",
        "customer": mk_cust("C-701", avg=0, home="Khulna"),
        "device_id": "DEV-X", "geo": "Khulna", "success": True,
    }, ck)
    ck.eq("N1 seq=3 ack", st, 200)

    # seq 4: TRANSFER at 23:45:00 with memo="  TrimCheck  " (exact 15m boundary for seq 6 at 24:00:00!)
    st, b4, _ = send(base_url, {
        "session_id": sid, "seq": 4, "type": "TRANSFER",
        "ts": "2026-12-10T23:45:00+06:00", "received_at": "2026-12-10T23:45:02+06:00",
        "customer": mk_cust("C-701", avg=0, home="Khulna"),
        "account_id": "A-701", "amount": 7000, "rail": "RTGS", "device_id": "DEV-X", "geo": "Khulna",
        "counterparty": {"account_id": "X-900", "bank": "BRAC", "name": "Vendor", "first_seen": "2026-11-30"},
        "memo": "  TrimCheck  ",
    }, ck)
    ck.eq("N1 seq=4 status", st, 200)
    # R-TIE-B matches (RTGS + non-null memo); R-TIE-A false (7000 <= 100000); R-UNKNOWN-WIN false (7m window unknown -> missing);
    # R-SKIPPED-ENABLED false ("7000" != 7000, f.cash_max_45m is null)
    ck.eq("N1 seq=4 decision", b4["decision"], "HOLD")
    ck.eq("N1 seq=4 matched_rules", b4["matched_rules"], ["R-TIE-B"])
    ck.eq("N1 seq=4 reason_codes", b4["reason_codes"], ["MULE_ACTIVITY"])
    # Disabled Z-DISABLED fact f.dev_fail_30m MUST NOT be present; enabled R-SKIPPED-ENABLED fact f.cash_max_45m MUST be null!
    ck.true("N1 seq=4 f.dev_fail_30m omitted", "f.dev_fail_30m" not in b4["facts"])
    ck.true("N1 seq=4 f.cash_max_45m present as None", "f.cash_max_45m" in b4["facts"] and b4["facts"]["f.cash_max_45m"] is None)
    # Unknown 7m window MUST NOT be in facts!
    ck.true("N1 seq=4 no unknown fact in facts", all(not k.startswith("unknown") for k in b4["facts"]))

    # seq 5: TRANSFER at 23:46:59 with memo=None (latest transfer memo is now None -> tests f.last_memo=None later!)
    st, b5, _ = send(base_url, {
        "session_id": sid, "seq": 5, "type": "TRANSFER",
        "ts": "2026-12-10T23:46:59+06:00", "received_at": "2026-12-10T23:47:00+06:00",
        "customer": mk_cust("C-701", avg=0, home="Khulna"),
        "account_id": "A-701", "amount": 200000, "rail": "NPSB", "device_id": "DEV-X", "geo": "Sylhet",
        "counterparty": {"account_id": "X-900", "bank": "BRAC", "name": "Vendor", "first_seen": "2026-11-30"},
    }, ck)
    # Matches R-TIE-A (HOLD), but hour 23 hold capacity (1) was used by seq 4 -> HOLD_CAPACITY_EXCEEDED -> APPROVE!
    ck.eq("N1 seq=5 decision", b5["decision"], "APPROVE")
    ck.eq("N1 seq=5 reason_codes", b5["reason_codes"], ["HOLD_CAPACITY_EXCEEDED"])
    ck.eq("N1 seq=5 matched_rules", b5["matched_rules"], ["R-TIE-A"])

    # seq 6: CARD_TXN at 2026-12-11T00:00:00+06:00 for 5_000_000_000 (exact 15m inclusive from 23:45:00!)
    # Tests: 64-bit integer threshold, R-DEEP-NEST (not(f.card_max_30m < 500) is True because f.card_max_30m is missing!),
    # f.out_count_15m == 2 (seq 4 at 23:45:00 inclusive + seq 5 at 23:46:59)
    st, b6, _ = send(base_url, {
        "session_id": sid, "seq": 6, "type": "CARD_TXN",
        "ts": "2026-12-11T00:00:00+06:00", "received_at": "2026-12-11T00:00:00+06:00",
        "customer": mk_cust("C-701", avg=0, home="Khulna"),
        "account_id": "A-701", "amount": 5000000000, "card_id": "CARD-9", "entry_mode": "ONLINE",
        "merchant": {"id": "M-INTL", "category": "LUXURY", "country": "BD"},
    }, ck)
    ck.eq("N1 seq=6 64-bit decline+freeze", b6["decision"], "DECLINE")
    ck.eq("N1 seq=6 matched_rules", b6["matched_rules"], ["R-TIE-A", "R-DEEP-NEST"])
    ck.eq("N1 seq=6 freeze action", b6["actions"], [{"type": "FREEZE", "account_id": "A-701"}])
    ck.eq("N1 seq=6 f.out_count_15m", b6["facts"].get("f.out_count_15m"), 2)
    ck.eq("N1 seq=6 f.card_max_30m", b6["facts"].get("f.card_max_30m"), None)

    # seq 7: ANALYST_VERDICT FRAUD on seq 4 -> releases 7000 hold on frozen A-701
    st, _, _ = send(base_url, {
        "session_id": sid, "seq": 7, "type": "ANALYST_VERDICT",
        "ts": "2026-12-11T00:01:00+06:00", "received_at": "2026-12-11T00:01:00+06:00",
        "ref_seq": 4, "verdict": "FRAUD",
    }, ck)
    ck.eq("N1 seq=7 verdict", st, 200)

    # seq 8: Duplicate ANALYST_VERDICT (new seq=8, same ref_seq=4) -> must NOT double-refund!
    st, _, _ = send(base_url, {
        "session_id": sid, "seq": 8, "type": "ANALYST_VERDICT",
        "ts": "2026-12-11T00:01:30+06:00", "received_at": "2026-12-11T00:01:30+06:00",
        "ref_seq": 4, "verdict": "FRAUD",
    }, ck)
    ck.eq("N1 seq=8 repeat verdict", st, 200)

    # seq 9: Money-out on frozen A-701 -> balance_after reflects exact release (+7000), NOT double-refunded!
    expected_bal = 6000000000 - 200000  # seq 4 held 7000 then released; seq 5 approved 200000; seq 6 declined
    st, b9, _ = send(base_url, {
        "session_id": sid, "seq": 9, "type": "BILL_PAY",
        "ts": "2026-12-11T00:02:00+06:00", "received_at": "2026-12-11T00:02:00+06:00",
        "customer": mk_cust("C-701", avg=0, home="Khulna"),
        "account_id": "A-701", "amount": 100, "biller_category": "INTERNET",
    }, ck)
    ck.eq("N1 seq=9 frozen decline", b9["decision"], "DECLINE")
    ck.eq("N1 seq=9 reason", b9["reason_codes"], ["ACCOUNT_FROZEN"])
    ck.eq("N1 seq=9 balance_after", b9["balance_after"], expected_bal)

    # seq 10: RULES_UPDATE testing built-in facts, f.last_memo=None, f.cust_amt_60m, and empty-list rules
    st, _, _ = send(base_url, {
        "session_id": sid, "seq": 10, "type": "RULES_UPDATE",
        "ts": "2026-12-11T00:03:00+06:00", "received_at": "2026-12-11T00:03:00+06:00",
        "rules": {
            "version": "CH-R2",
            "default": {"decision": "APPROVE", "reason": "NONE"},
            "rules": [
                {
                    "id": "R-BUILTINS",
                    "priority": 10,
                    "enabled": True,
                    "text": 'If the customer\'s latest transfer memo is missing or null, and the customer\'s sum of amounts over earlier transfers or logins in the 60 minutes before this event is 1000 or more, and the transaction amount as a percentage of the customer\'s average monthly outgoing amount is at least 100, and the payee\'s first paid days ago in Dhaka is 10 or more, and full minutes since the customer last added this payee as a beneficiary is 20 or more, hold it for the analysts as a social engineering scam, and keep checking the rest.',
                },
                {
                    "id": "R-EMPTY-AND-EXACT",
                    "priority": 20,
                    "enabled": True,
                    "text": 'If the memo is equal to "TrimCheck" or the transfer rail is one of an empty list of values, which is never true, decline it as mule activity, and don\'t check any further rules.',
                },
            ],
        },
    }, ck)
    ck.eq("N1 seq=10 rules update", st, 200)

    # Note: A-702 belongs to C-702; let's send seq=11 from A-701? Wait A-701 is frozen so it won't reach rules!
    # Let's send seq=11 from A-702 (C-702) after adding beneficiary + transfer + login, to hit R-BUILTINS!
    st, _, _ = send(base_url, {
        "session_id": sid, "seq": 11, "type": "BENEFICIARY_ADD",
        "ts": "2026-12-11T00:05:00+06:00", "received_at": "2026-12-11T00:05:00+06:00",
        "customer": mk_cust("C-702", avg=0, home="Barishal"),
        "beneficiary": {"account_id": "X-901", "bank": "City", "name": "Payee2"},
    }, ck)
    st, _, _ = send(base_url, {
        "session_id": sid, "seq": 12, "type": "TRANSFER",
        "ts": "2026-12-11T00:10:00+06:00", "received_at": "2026-12-11T00:10:00+06:00",
        "customer": mk_cust("C-702", avg=0, home="Barishal"),
        "account_id": "A-702", "amount": 2000, "rail": "BEFTN", "device_id": "DEV-2", "geo": "Barishal",
        "counterparty": {"account_id": "X-901", "bank": "City", "name": "Payee2", "first_seen": "2026-11-30"},
        "memo": None,
    }, ck)
    # seq=13 at 00:26:59 -> 21 mins 59 secs after 00:05:00 -> mins_since_beneficiary_add = 21 (rounded down)!
    # avg_monthly_out=0 -> amount=500 -> txn.amount_pct_of_monthly_avg = 50000!
    # memo="TrimCheck" (exact) vs "  TrimCheck  " -> wait! Let's send memo="  TrimCheck  " (untrimmed) so R-EMPTY-AND-EXACT does NOT match!
    st, b13, _ = send(base_url, {
        "session_id": sid, "seq": 13, "type": "TRANSFER",
        "ts": "2026-12-11T00:26:59+06:00", "received_at": "2026-12-11T00:26:59+06:00",
        "customer": mk_cust("C-702", avg=0, home="Barishal"),
        "account_id": "A-702", "amount": 500, "rail": "BEFTN", "device_id": "DEV-2", "geo": "Barishal",
        "counterparty": {"account_id": "X-901", "bank": "City", "name": "Payee2", "first_seen": "2026-11-30"},
        "memo": "  TrimCheck  ",
    }, ck)
    ck.eq("N1 seq=13 decision", b13["decision"], "HOLD")
    ck.eq("N1 seq=13 matched_rules", b13["matched_rules"], ["R-BUILTINS"])
    ck.eq("N1 seq=13 f.last_memo", b13["facts"].get("f.last_memo"), None)
    ck.eq("N1 seq=13 f.cust_amt_60m", b13["facts"].get("f.cust_amt_60m"), 2000)
    ck.eq("N1 seq=13 pct_of_avg_zero", b13["facts"].get("txn.amount_pct_of_monthly_avg"), 50000)
    ck.eq("N1 seq=13 first_seen_days", b13["facts"].get("counterparty.first_seen_days"), 11)
    ck.eq("N1 seq=13 mins_since_ben_add", b13["facts"].get("counterparty.mins_since_beneficiary_add"), 21)


def challenge_night_2_ooo_drops_and_rush(base_url: str, run_id: str, ck: Checker) -> None:
    """Tests same account_id A-701 isolated from Night 1, 2 consecutive drops, 8-item scrambled wave + dupes, 30-req rush."""
    sid = f"CH-N2-{run_id}"
    st, _, _ = send(base_url, {
        "session_id": sid, "seq": 1, "type": "SESSION_START",
        "ts": "2026-12-10T22:00:00+06:00", "received_at": "2026-12-10T22:00:00+06:00",
        "config": {
            "night_start": "2026-12-10T22:00:00+06:00",
            "night_end": "2026-12-11T04:00:00+06:00",
            "hold_capacity_per_hour": 3,
            "gap_timeout_ms": 1500,
            "accounts": [{"account_id": "A-701", "customer_id": "C-701", "balance": 15000}],
            "rules": {"version": "CH-N2-R1", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": []},
        },
    }, ck)
    ck.eq("N2 start", st, 200)

    # Validation checks that must NOT consume seq=2
    for label, payload, raw, exp in [
        ("INVALID_FIELD bool seq", {"session_id": sid, "seq": True, "type": "SESSION_END", "ts": "2026-12-10T22:01:00+06:00", "received_at": "2026-12-10T22:01:00+06:00"}, None, (400, {"error": "INVALID_FIELD"})),
        ("INVALID_FIELD bad date", {
            "session_id": sid, "seq": 2, "type": "TRANSFER",
            "ts": "2026-12-10T22:01:00+06:00", "received_at": "2026-12-10T22:01:00+06:00",
            "customer": mk_cust("C-701", 1000, "Dhaka"), "account_id": "A-701", "amount": 100, "rail": "NPSB",
            "device_id": "D", "geo": "Dhaka",
            "counterparty": {"account_id": "X-1", "bank": "B", "name": "N", "first_seen": "2026-02-30"},
        }, None, (400, {"error": "INVALID_FIELD"})),
        ("INVALID_FIELD bad rail", {
            "session_id": sid, "seq": 2, "type": "TRANSFER",
            "ts": "2026-12-10T22:01:00+06:00", "received_at": "2026-12-10T22:01:00+06:00",
            "customer": mk_cust("C-701", 1000, "Dhaka"), "account_id": "A-701", "amount": 100, "rail": "SWIFT",
            "device_id": "D", "geo": "Dhaka",
            "counterparty": {"account_id": "X-1", "bank": "B", "name": "N", "first_seen": None},
        }, None, (400, {"error": "INVALID_FIELD"})),
    ]:
        s, b, _ = send(base_url, payload, ck, raw=raw)
        ck.eq(label, (s, b), exp)

    # Wave [seq 7, 5, 6, 3, 4, 2] + duplicate seq 5 arriving while seq 2 is delayed 120ms
    wave = [
        {"seq": 7, "amt": 200},
        {"seq": 5, "amt": 200},
        {"seq": 6, "amt": 200},
        {"seq": 3, "amt": 200},
        {"seq": 4, "amt": 200},
        {"seq": 5, "amt": 200},  # duplicate while buffered!
        {"seq": 2, "amt": 200},  # delayed!
    ]

    def _fire(item, delay):
        time.sleep(delay)
        ev = {
            "session_id": sid, "seq": item["seq"], "type": "BILL_PAY",
            "ts": f"2026-12-10T22:01:{10 + item['seq']:02d}+06:00",
            "received_at": f"2026-12-10T22:01:{10 + item['seq']:02d}+06:00",
            "customer": mk_cust("C-701", 1000, "Dhaka"), "account_id": "A-701",
            "amount": item["amt"], "biller_category": "ELECTRICITY",
        }
        return item["seq"], send(base_url, ev, ck)

    with ThreadPoolExecutor(max_workers=7) as pool:
        futs = [pool.submit(_fire, w, 0.12 if w["seq"] == 2 else idx * 0.01) for idx, w in enumerate(wave)]
        res = [f.result() for f in futs]

    by_seq_5 = [b["balance_after"] for sq, (_, b, _) in res if sq == 5]
    ck.eq("N2 dup seq=5 while buffered identical balance", by_seq_5, [14200, 14200])
    # Balance after seq 2..7 (6 * 200 = 1200 spent) = 13800
    bal7 = [b["balance_after"] for sq, (_, b, _) in res if sq == 7][0]
    ck.eq("N2 isolation + ooo balance after seq=7", bal7, 13800)

    # Drop seq 8 AND seq 9 consecutively; send seq 10 -> waits ~3s (<8s), succeeds!
    t_start_drop = time.monotonic()
    st10, b10, _ = send(base_url, {
        "session_id": sid, "seq": 10, "type": "MFS_CASHOUT",
        "ts": "2026-12-10T22:02:00+06:00", "received_at": "2026-12-10T22:02:00+06:00",
        "customer": mk_cust("C-701", 1000, "Dhaka"), "account_id": "A-701",
        "amount": 800, "agent_id": "AG-7", "geo": "Dhaka",
    }, ck)
    ck.eq("N2 2 consecutive drops seq=10 ok", st10, 200)
    ck.eq("N2 seq=10 balance_after", b10["balance_after"], 13000)

    # 30-request rush hour: seq 11..40, each 1000 Taka -> 13 APPROVE, 17 INSUFFICIENT_FUNDS
    rush = [
        {
            "session_id": sid, "seq": k, "type": "BILL_PAY",
            "ts": f"2026-12-10T22:05:{k:02d}+06:00",
            "received_at": f"2026-12-10T22:05:{k:02d}+06:00",
            "customer": mk_cust("C-701", 1000, "Dhaka"), "account_id": "A-701",
            "amount": 1000, "biller_category": "WATER",
        }
        for k in range(11, 41)
    ]
    with ThreadPoolExecutor(max_workers=30) as pool:
        r_resps = list(pool.map(lambda e: send(base_url, e, ck), reversed(rush)))

    ck.eq("N2 30-req rush approves", sum(1 for _, b, _ in r_resps if b["decision"] == "APPROVE"), 13)
    ck.eq("N2 30-req rush insuff", sum(1 for _, b, _ in r_resps if b["reason_codes"] == ["INSUFFICIENT_FUNDS"]), 17)

    # Ensure >= 4.1s after seq 8/9 were given up, then send late seq 8 and seq 9 -> 409 STALE_SEQ
    wait_rem = 7.2 - (time.monotonic() - t_start_drop)
    if wait_rem > 0:
        time.sleep(wait_rem)
    for stale_seq in (8, 9):
        st_s, b_s, _ = send(base_url, {
            "session_id": sid, "seq": stale_seq, "type": "BILL_PAY",
            "ts": f"2026-12-10T22:01:{30 + stale_seq:02d}+06:00",
            "received_at": "2026-12-10T22:12:00+06:00",
            "customer": mk_cust("C-701", 1000, "Dhaka"), "account_id": "A-701",
            "amount": 100, "biller_category": "GAS",
        }, ck)
        ck.eq(f"N2 late seq={stale_seq} STALE_SEQ", (st_s, b_s), (409, {"error": "STALE_SEQ"}))


def main() -> int:
    base_url = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "http://127.0.0.1:8000"
    print(f"Running adversarial challenge suite against {base_url} ...")
    ck = Checker()
    run_id = uuid.uuid4().hex[:6]

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(challenge_night_1_rules_features_and_ledger, base_url, run_id, ck)
        f2 = pool.submit(challenge_night_2_ooo_drops_and_rush, base_url, run_id, ck)
        f1.result()
        f2.result()

    print(f"\n=== CHALLENGE REPORT ===")
    print(f"  Checks passed: {ck.passed}/{ck.passed + ck.failed}")
    print(f"  Max latency  : {ck.max_lat:.3f} s (limit 8.000 s)")
    if ck.errors:
        print(f"  FAILURES ({len(ck.errors)}):")
        for e in ck.errors[:20]:
            print("   -", e)
        return 1
    print("  ALL ADVERSARIAL CHECKS PASSED!")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
