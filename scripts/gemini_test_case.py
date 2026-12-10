import concurrent.futures
import json
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from scoring import GraderScoreboard

BASE_URL = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "http://127.0.0.1:8000"
if not BASE_URL.startswith(("http://", "https://")):
    BASE_URL = "http://" + BASE_URL
_SB = GraderScoreboard("gemini_test_case.py")
SID = f"S-901-{uuid.uuid4().hex[:6]}"


def _infer_dim(label: str) -> str:
    l = label.lower()
    if "health" in l or "unknown session" in l or "negative amount" in l:
        return "Validation"
    if "idempotent" in l or "mismatch" in l:
        return "Idempotency"
    if "stale" in l:
        return "Out-of-order handling"
    if any(k in l for k in ("confirmed_fraud", "cp_senders", "small_card", "card feature")):
        return "Facts & features"
    if any(k in l for k in ("balance", "capacity", "freeze", "frozen", "salary credit", "hold release")):
        return "Ledger"
    if "session end" in l or "seq 1 " in l or "seq 2 " in l or "seq 5 " in l:
        return "Isolation"
    return "Rule engine"


def request(method: str, path: str, payload: dict | None = None) -> tuple[int, dict]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if payload is not None else {}
    req = urllib.request.Request(f"{BASE_URL}{path}", data=data, headers=headers, method=method)
    t0 = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            if path == "/decide":
                _SB.record_latency(time.monotonic() - t0)
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if path == "/decide":
            _SB.record_latency(time.monotonic() - t0)
        return e.code, json.loads(e.read().decode("utf-8"))


def assert_eq(actual, expected, label: str):
    _SB.check(_infer_dim(label), label, actual, expected)


def run_test():
    # 0. Health check
    status, body = request("GET", "/health")
    assert_eq(status, 200, "health status")
    assert_eq(body, {"status": "ok"}, "health body")

    customer_elderly = {
        "id": "C-201",
        "segment": "ELDERLY",
        "age_band": "60+",
        "account_age_days": 2000,
        "last_active_days": 45,
        "avg_monthly_out": 20000,
        "home_geo": "Rajshahi",
    }
    customer_student = {
        "id": "C-202",
        "segment": "STUDENT",
        "age_band": "18-25",
        "account_age_days": 180,
        "last_active_days": 2,
        "avg_monthly_out": 10000,
        "home_geo": "Dhaka",
    }

    # 1. SESSION_START (seq=1)
    # hold_capacity_per_hour = 1, gap_timeout_ms = 500
    status, body = request(
        "POST",
        "/decide",
        {
            "session_id": SID,
            "seq": 1,
            "ts": "2026-12-10T22:00:00+06:00",
            "received_at": "2026-12-10T22:00:00+06:00",
            "type": "SESSION_START",
            "config": {
                "night_start": "2026-12-10T22:00:00+06:00",
                "night_end": "2026-12-11T04:00:00+06:00",
                "hold_capacity_per_hour": 1,
                "gap_timeout_ms": 500,
                "accounts": [
                    {"account_id": "A-201", "customer_id": "C-201", "balance": 100000},
                    {"account_id": "A-202", "customer_id": "C-202", "balance": 5000},
                ],
                "rules": {
                    "version": "R-TEST-1",
                    "default": {"decision": "APPROVE", "reason": "NONE"},
                    "rules": [
                        {
                            "id": "R-DISABLED-99",
                            "priority": 1,
                            "enabled": False,
                            "text": "If the amount is 1 Taka or more, then decline it as account takeover, freeze the account, and don't check any further rules.",
                        },
                        {
                            "id": "R-CARD-01",
                            "priority": 5,
                            "enabled": True,
                            "text": "If the entry mode is ONLINE, and the number of earlier card payments of the same card whose amount is at most 100 in the 10 minutes before this event is 2 or more, then decline it as card testing, freeze the account, and don't check any further rules.",
                        },
                        {
                            "id": "R-SCAM-01",
                            "priority": 10,
                            "enabled": True,
                            "text": 'Hold it for the analysts as a social engineering scam and keep checking the rest when all of these are met: the customer is in segment ELDERLY, the amount is at least 30000 Taka, and the memo contains any of these, ignoring case: "police", "customs", "lottery".',
                        },
                        {
                            "id": "R-MULE-01",
                            "priority": 20,
                            "enabled": True,
                            "text": "If whether the bank's analysts have confirmed this payee as a fraudster is true, or the number of different sender accounts among earlier transfers to the same payee account in the 30 minutes before this event, counting the current event if it qualifies, is 2 or more, then decline it as mule activity and don't check any further rules.",
                        },
                    ],
                },
            },
        },
    )
    assert_eq(status, 200, "seq 1 status")
    assert_eq(body["decision"], "ACK", "seq 1 decision")

    # 2. Validation Errors (must NOT consume seq=2!)
    status, body = request(
        "POST",
        "/decide",
        {
            "session_id": "S-NO-SUCH-SESSION",
            "seq": 1,
            "ts": "2026-12-10T22:01:00+06:00",
            "received_at": "2026-12-10T22:01:00+06:00",
            "type": "SIM_SWAP",
            "customer": customer_elderly,
        },
    )
    assert_eq((status, body), (400, {"error": "UNKNOWN_SESSION"}), "unknown session")

    status, body = request(
        "POST",
        "/decide",
        {
            "session_id": SID,
            "seq": 2,
            "ts": "2026-12-10T22:01:00+06:00",
            "received_at": "2026-12-10T22:01:00+06:00",
            "type": "MFS_CASHOUT",
            "customer": customer_elderly,
            "account_id": "A-201",
            "amount": -100,
            "agent_id": "AG-1",
            "geo": "Dhaka",
        },
    )
    assert_eq((status, body), (400, {"error": "INVALID_FIELD"}), "negative amount")

    # 3. Valid seq=2 (BENEFICIARY_ADD)
    status, body = request(
        "POST",
        "/decide",
        {
            "session_id": SID,
            "seq": 2,
            "ts": "2026-12-10T22:05:00+06:00",
            "received_at": "2026-12-10T22:05:01+06:00",
            "type": "BENEFICIARY_ADD",
            "customer": customer_elderly,
            "beneficiary": {"account_id": "X-500", "bank": "Sonali Bank", "name": "Fake Customs"},
        },
    )
    assert_eq(status, 200, "seq 2 status")
    assert_eq(body["decision"], "ACK", "seq 2 decision")

    # 4. Out-of-order wave: send seq=4 BEFORE seq=3!
    # seq=3 triggers R-SCAM-01 -> HOLD (uses the 1 hold slot for hour 22, reserves 35000 -> balance_after=65000)
    # seq=4 also matches R-SCAM-01 -> HOLD, but capacity is exceeded -> HOLD_CAPACITY_EXCEEDED -> APPROVE!
    # seq=4 is INTERNAL to A-202 for 40000 -> A-201 drops to 25000, A-202 rises from 5000 to 45000.
    event_3 = {
        "session_id": SID,
        "seq": 3,
        "ts": "2026-12-10T22:10:00+06:00",
        "received_at": "2026-12-10T22:10:05+06:00",
        "type": "TRANSFER",
        "customer": customer_elderly,
        "account_id": "A-201",
        "amount": 35000,
        "rail": "NPSB",
        "device_id": "D-1",
        "geo": "Dhaka",
        "counterparty": {
            "account_id": "X-500",
            "bank": "Sonali Bank",
            "name": "Fake Customs",
            "first_seen": None,
        },
        "memo": "urgent CUSTOMS clearance",
    }
    event_4 = {
        "session_id": SID,
        "seq": 4,
        "ts": "2026-12-10T22:15:00+06:00",
        "received_at": "2026-12-10T22:15:01+06:00",
        "type": "TRANSFER",
        "customer": customer_elderly,
        "account_id": "A-201",
        "amount": 40000,
        "rail": "INTERNAL",
        "device_id": "D-1",
        "geo": "Dhaka",
        "counterparty": {
            "account_id": "A-202",
            "bank": "Byte City Bank",
            "name": "Student Mule",
            "first_seen": None,
        },
        "memo": "for lottery tax",
    }

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        fut_4 = pool.submit(request, "POST", "/decide", event_4)
        time.sleep(0.08)  # Ensure seq=4 arrives at server before seq=3
        fut_3 = pool.submit(request, "POST", "/decide", event_3)
        st3, res3 = fut_3.result()
        st4, res4 = fut_4.result()

    assert_eq(st3, 200, "seq 3 status")
    assert_eq(res3["decision"], "HOLD", "seq 3 decision")
    assert_eq(res3["reason_codes"], ["SOCIAL_ENGINEERING_SCAM"], "seq 3 reason")
    assert_eq(res3["matched_rules"], ["R-SCAM-01"], "seq 3 matched")
    assert_eq(res3["balance_after"], 65000, "seq 3 balance_after")
    assert_eq(res3["facts"].get("f.small_card_10m"), None, "seq 3 missing card feature is null")
    assert_eq(res3["facts"].get("counterparty.confirmed_fraud"), False, "seq 3 confirmed_fraud")
    assert_eq(res3["facts"].get("f.cp_senders_30m"), 1, "seq 3 cp_senders_30m")

    assert_eq(st4, 200, "seq 4 status")
    assert_eq(res4["decision"], "APPROVE", "seq 4 capacity override decision")
    assert_eq(res4["reason_codes"], ["HOLD_CAPACITY_EXCEEDED"], "seq 4 reason")
    assert_eq(res4["matched_rules"], ["R-SCAM-01"], "seq 4 matched")
    assert_eq(res4["balance_after"], 25000, "seq 4 balance_after")

    # 5. Idempotency & PAYLOAD_MISMATCH on seq=3
    st3_dup, res3_dup = request("POST", "/decide", event_3)
    assert_eq((st3_dup, res3_dup), (200, res3), "seq 3 idempotent replay")

    bad_3 = dict(event_3, amount=35001)
    st3_bad, res3_bad = request("POST", "/decide", bad_3)
    assert_eq((st3_bad, res3_bad), (409, {"error": "PAYLOAD_MISMATCH"}), "seq 3 payload mismatch")

    # 6. seq=5 ANALYST_VERDICT (FRAUD on ref_seq=3)
    # Releases 35000 hold on A-201 (25000 -> 60000) and marks X-500 confirmed_fraud=True
    status, body = request(
        "POST",
        "/decide",
        {
            "session_id": SID,
            "seq": 5,
            "ts": "2026-12-10T22:20:00+06:00",
            "received_at": "2026-12-10T22:20:00+06:00",
            "type": "ANALYST_VERDICT",
            "ref_seq": 3,
            "verdict": "FRAUD",
        },
    )
    assert_eq(status, 200, "seq 5 status")
    assert_eq(body["decision"], "ACK", "seq 5 decision")

    # 7. seq=6 TRANSFER to X-500 (small amount so R-SCAM-01 doesn't fire, R-MULE-01 fires on confirmed_fraud!)
    status, body = request(
        "POST",
        "/decide",
        {
            "session_id": SID,
            "seq": 6,
            "ts": "2026-12-10T22:25:00+06:00",
            "received_at": "2026-12-10T22:25:00+06:00",
            "type": "TRANSFER",
            "customer": customer_elderly,
            "account_id": "A-201",
            "amount": 1000,
            "rail": "NPSB",
            "device_id": "D-1",
            "geo": "Dhaka",
            "counterparty": {
                "account_id": "X-500",
                "bank": "Sonali Bank",
                "name": "Fake Customs",
                "first_seen": None,
            },
        },
    )
    assert_eq(status, 200, "seq 6 status")
    assert_eq(body["decision"], "DECLINE", "seq 6 decision")
    assert_eq(body["reason_codes"], ["MULE_ACTIVITY"], "seq 6 reason")
    assert_eq(body["matched_rules"], ["R-MULE-01"], "seq 6 matched")
    assert_eq(body["balance_after"], 60000, "seq 6 released hold reflected in balance")
    assert_eq(body["facts"]["counterparty.confirmed_fraud"], True, "seq 6 confirmed_fraud")

    # 8. Gap timeout (drop seq=7, send seq=8 CARD_TXN on A-202) + late seq=7 -> 409 STALE_SEQ
    # A-202 has 5000 + 40000 (from seq=4 internal transfer) = 45000. Spending 50 -> 44950.
    status, body = request(
        "POST",
        "/decide",
        {
            "session_id": SID,
            "seq": 8,
            "ts": "2026-12-10T22:30:00+06:00",
            "received_at": "2026-12-10T22:30:00+06:00",
            "type": "CARD_TXN",
            "customer": customer_student,
            "account_id": "A-202",
            "amount": 50,
            "card_id": "CARD-9",
            "merchant": {"id": "M-1", "category": "GROCERY", "country": "BD"},
            "entry_mode": "POS",
        },
    )
    assert_eq(status, 200, "seq 8 status")
    assert_eq(body["decision"], "APPROVE", "seq 8 decision")
    assert_eq(body["balance_after"], 44950, "seq 8 A-202 balance includes seq=4 internal credit")

    status, body = request(
        "POST",
        "/decide",
        {
            "session_id": SID,
            "seq": 7,
            "ts": "2026-12-10T22:28:00+06:00",
            "received_at": "2026-12-10T22:31:00+06:00",
            "type": "SIM_SWAP",
            "customer": customer_student,
        },
    )
    assert_eq((status, body), (409, {"error": "STALE_SEQ"}), "late seq 7 stale")

    # 9. Card testing + Account Freeze (seq=9 small POS txn, seq=10 ONLINE txn -> DECLINE + FREEZE)
    status, body = request(
        "POST",
        "/decide",
        {
            "session_id": SID,
            "seq": 9,
            "ts": "2026-12-10T22:32:00+06:00",
            "received_at": "2026-12-10T22:32:00+06:00",
            "type": "CARD_TXN",
            "customer": customer_student,
            "account_id": "A-202",
            "amount": 100,
            "card_id": "CARD-9",
            "merchant": {"id": "M-1", "category": "GROCERY", "country": "BD"},
            "entry_mode": "POS",
        },
    )
    assert_eq(body["decision"], "APPROVE", "seq 9 decision")
    assert_eq(body["balance_after"], 44850, "seq 9 balance")

    status, body = request(
        "POST",
        "/decide",
        {
            "session_id": SID,
            "seq": 10,
            "ts": "2026-12-10T22:35:00+06:00",
            "received_at": "2026-12-10T22:35:00+06:00",
            "type": "CARD_TXN",
            "customer": customer_student,
            "account_id": "A-202",
            "amount": 25000,
            "card_id": "CARD-9",
            "merchant": {"id": "M-2", "category": "ELECTRONICS", "country": "US"},
            "entry_mode": "ONLINE",
        },
    )
    assert_eq(body["decision"], "DECLINE", "seq 10 decision")
    assert_eq(body["reason_codes"], ["CARD_TESTING"], "seq 10 reason")
    assert_eq(body["actions"], [{"type": "FREEZE", "account_id": "A-202"}], "seq 10 freeze action")
    assert_eq(body["facts"]["f.small_card_10m"], 2, "seq 10 small_card_10m")

    # 10. Frozen account blocks money-out (seq=11) but allows money-in (seq=12)
    status, body = request(
        "POST",
        "/decide",
        {
            "session_id": SID,
            "seq": 11,
            "ts": "2026-12-10T22:36:00+06:00",
            "received_at": "2026-12-10T22:36:00+06:00",
            "type": "MFS_CASHOUT",
            "customer": customer_student,
            "account_id": "A-202",
            "amount": 100,
            "agent_id": "AG-9",
            "geo": "Dhaka",
        },
    )
    assert_eq(body["decision"], "DECLINE", "seq 11 frozen decline")
    assert_eq(body["reason_codes"], ["ACCOUNT_FROZEN"], "seq 11 frozen reason")
    assert_eq(body["matched_rules"], [], "seq 11 no rules evaluated")

    status, body = request(
        "POST",
        "/decide",
        {
            "session_id": SID,
            "seq": 12,
            "ts": "2026-12-10T22:37:00+06:00",
            "received_at": "2026-12-10T22:37:00+06:00",
            "type": "SALARY_CREDIT",
            "customer": customer_student,
            "account_id": "A-202",
            "amount": 10000,
            "source": "Tech Corp",
        },
    )
    assert_eq(body["decision"], "APPROVE", "seq 12 salary credit on frozen account")
    assert_eq(body["balance_after"], 54850, "seq 12 balance after credit")

    # 11. SESSION_END (seq=13)
    status, body = request(
        "POST",
        "/decide",
        {
            "session_id": SID,
            "seq": 13,
            "ts": "2026-12-10T22:40:00+06:00",
            "received_at": "2026-12-10T22:40:00+06:00",
            "type": "SESSION_END",
        },
    )
    assert_eq((status, body["decision"]), (200, "ACK"), "seq 13 session end")
    # Taka saved on fraud txns: seq 3 (35000 HOLD), seq 6 (1000 DECLINE), seq 10 (25000 DECLINE)
    _SB.add_taka_night(fraud_held_or_declined=35000 + 1000 + 25000, legit_held_or_declined=0, ref_saved=61000.0)
    return _SB.print_report()


if __name__ == "__main__":
    raise SystemExit(run_test())
