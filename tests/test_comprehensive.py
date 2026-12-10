"""Comprehensive test suite covering every Night Watch specification requirement."""

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

import pytest
import requests

from night_watch.compiler import RuleCompiler, compile_rule_deterministic
from night_watch.engine import compute_fact_value, eval_condition
from night_watch.server import create_server


def _cust(cid="C-1", avg=30000, home="Dhaka", seg="SALARIED", age="26-35"):
    return {
        "id": cid,
        "segment": seg,
        "age_band": age,
        "account_age_days": 500,
        "last_active_days": 2,
        "avg_monthly_out": avg,
        "home_geo": home,
    }


def _start_event(
    sid="S-1",
    accounts=None,
    rules=None,
    hold_cap=5,
    gap_ms=200,
    ts="2026-12-10T22:00:00+06:00",
):
    if accounts is None:
        accounts = [
            {"account_id": "A-1", "customer_id": "C-1", "balance": 100000},
            {"account_id": "A-2", "customer_id": "C-2", "balance": 50000},
        ]
    if rules is None:
        rules = {
            "version": "R-1",
            "default": {"decision": "APPROVE", "reason": "NONE"},
            "rules": [],
        }
    return {
        "session_id": sid,
        "seq": 1,
        "type": "SESSION_START",
        "ts": ts,
        "received_at": ts,
        "config": {
            "night_start": "2026-12-10T22:00:00+06:00",
            "night_end": "2026-12-11T04:00:00+06:00",
            "hold_capacity_per_hour": hold_cap,
            "gap_timeout_ms": gap_ms,
            "accounts": accounts,
            "rules": rules,
        },
    }


@pytest.fixture
def live_server():
    server = create_server(host="127.0.0.1", port=0, compiler=RuleCompiler(api_key=""))
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{port}"
    server.shutdown()
    server.server_close()


def test_validation_errors_and_no_seq_consumption(live_server):
    # 1. MALFORMED_JSON
    r = requests.post(f"{live_server}/decide", data=b"{bad json", timeout=2)
    assert r.status_code == 400 and r.json() == {"error": "MALFORMED_JSON"}
    r = requests.post(f"{live_server}/decide", json=[1, 2, 3], timeout=2)
    assert r.status_code == 400 and r.json() == {"error": "MALFORMED_JSON"}

    # 2. UNKNOWN_SESSION
    r = requests.post(
        f"{live_server}/decide",
        json={
            "session_id": "NO-SUCH",
            "seq": 2,
            "type": "SESSION_END",
            "ts": "2026-12-10T22:01:00+06:00",
            "received_at": "2026-12-10T22:01:00+06:00",
        },
        timeout=2,
    )
    assert r.status_code == 400 and r.json() == {"error": "UNKNOWN_SESSION"}

    # Start valid session
    r = requests.post(f"{live_server}/decide", json=_start_event(), timeout=2)
    assert r.status_code == 200

    # 3. UNKNOWN_TYPE
    r = requests.post(
        f"{live_server}/decide",
        json={
            "session_id": "S-1",
            "seq": 2,
            "type": "BOGUS",
            "ts": "2026-12-10T22:01:00+06:00",
            "received_at": "2026-12-10T22:01:00+06:00",
        },
        timeout=2,
    )
    assert r.status_code == 400 and r.json() == {"error": "UNKNOWN_TYPE"}

    # 4. MISSING_FIELD (counterparty.first_seen key missing, vs null allowed)
    bad_tr = {
        "session_id": "S-1",
        "seq": 2,
        "type": "TRANSFER",
        "ts": "2026-12-10T22:01:00+06:00",
        "received_at": "2026-12-10T22:01:00+06:00",
        "customer": _cust(),
        "account_id": "A-1",
        "amount": 500,
        "rail": "NPSB",
        "device_id": "D-1",
        "geo": "Dhaka",
        "counterparty": {"account_id": "X-1", "bank": "EBL", "name": "Foo"},
    }
    r = requests.post(f"{live_server}/decide", json=bad_tr, timeout=2)
    assert r.status_code == 400 and r.json() == {"error": "MISSING_FIELD"}

    # 5. INVALID_FIELD (amount=0, bool amount, bad timestamp, received_at < ts)
    bad_tr["counterparty"]["first_seen"] = None
    bad_tr["amount"] = 0
    r = requests.post(f"{live_server}/decide", json=bad_tr, timeout=2)
    assert r.status_code == 400 and r.json() == {"error": "INVALID_FIELD"}

    bad_tr["amount"] = True
    r = requests.post(f"{live_server}/decide", json=bad_tr, timeout=2)
    assert r.status_code == 400 and r.json() == {"error": "INVALID_FIELD"}

    bad_tr["amount"] = 500
    bad_tr["received_at"] = "2026-12-10T21:59:00+06:00"
    r = requests.post(f"{live_server}/decide", json=bad_tr, timeout=2)
    assert r.status_code == 400 and r.json() == {"error": "INVALID_FIELD"}

    # 6. UNKNOWN_ACCOUNT (sender and INTERNAL counterparty)
    bad_tr["received_at"] = "2026-12-10T22:01:00+06:00"
    bad_tr["account_id"] = "A-999"
    r = requests.post(f"{live_server}/decide", json=bad_tr, timeout=2)
    assert r.status_code == 400 and r.json() == {"error": "UNKNOWN_ACCOUNT"}

    bad_tr["account_id"] = "A-1"
    bad_tr["rail"] = "INTERNAL"
    bad_tr["counterparty"]["account_id"] = "A-999"
    r = requests.post(f"{live_server}/decide", json=bad_tr, timeout=2)
    assert r.status_code == 400 and r.json() == {"error": "UNKNOWN_ACCOUNT"}

    # Verify seq=2 was NOT consumed by any of the 400 errors!
    good_tr = dict(bad_tr)
    good_tr["rail"] = "NPSB"
    good_tr["counterparty"] = {"account_id": "X-1", "bank": "EBL", "name": "Foo", "first_seen": None}
    r = requests.post(f"{live_server}/decide", json=good_tr, timeout=2)
    assert r.status_code == 200
    assert r.json()["decision"] == "APPROVE"
    assert r.json()["balance_after"] == 99500


def test_gap_timeout_stale_seq_and_idempotency(live_server):
    r = requests.post(f"{live_server}/decide", json=_start_event(sid="S-GAP", gap_ms=200), timeout=2)
    assert r.status_code == 200

    # seq=2 is dropped; send seq=3 and duplicate seq=3 concurrently
    ev3 = {
        "session_id": "S-GAP",
        "seq": 3,
        "type": "SALARY_CREDIT",
        "ts": "2026-12-10T22:05:00+06:00",
        "received_at": "2026-12-10T22:05:01+06:00",
        "customer": _cust(),
        "account_id": "A-1",
        "amount": 5000,
        "source": "ACME",
    }

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(requests.post, f"{live_server}/decide", json=ev3, timeout=3)
        time.sleep(0.05)
        f2 = pool.submit(requests.post, f"{live_server}/decide", json=ev3, timeout=3)
        r1 = f1.result()
        r2 = f2.result()

    assert r1.status_code == 200 and r2.status_code == 200
    assert r1.json() == r2.json()
    assert r1.json()["balance_after"] == 105000

    # Late arrival of seq=2 -> 409 STALE_SEQ
    ev2 = {
        "session_id": "S-GAP",
        "seq": 2,
        "type": "LOGIN",
        "ts": "2026-12-10T22:02:00+06:00",
        "received_at": "2026-12-10T22:08:00+06:00",
        "customer": _cust(),
        "device_id": "D-1",
        "geo": "Dhaka",
        "success": False,
    }
    r_stale = requests.post(f"{live_server}/decide", json=ev2, timeout=2)
    assert r_stale.status_code == 409 and r_stale.json() == {"error": "STALE_SEQ"}

    # PAYLOAD_MISMATCH on seq=3
    ev3_mod = dict(ev3)
    ev3_mod["amount"] = 9999
    r_mm = requests.post(f"{live_server}/decide", json=ev3_mod, timeout=2)
    assert r_mm.status_code == 409 and r_mm.json() == {"error": "PAYLOAD_MISMATCH"}

    # Duplicate of seq=3 returns exact same response even later
    r_dup = requests.post(f"{live_server}/decide", json=ev3, timeout=2)
    assert r_dup.status_code == 200 and r_dup.json() == r1.json()


def test_concurrency_rush_hour_balance_integrity(live_server):
    # Balance is 10000; 20 concurrent withdrawals of 1000 each -> exactly 10 APPROVE, 10 INSUFFICIENT_FUNDS
    r = requests.post(
        f"{live_server}/decide",
        json=_start_event(
            sid="S-RUSH",
            accounts=[{"account_id": "A-1", "customer_id": "C-1", "balance": 10000}],
            gap_ms=400,
        ),
        timeout=2,
    )
    assert r.status_code == 200

    events = []
    for k in range(2, 22):
        sec = 10 + k
        events.append({
            "session_id": "S-RUSH",
            "seq": k,
            "type": "BILL_PAY",
            "ts": f"2026-12-10T22:01:{sec:02d}+06:00",
            "received_at": f"2026-12-10T22:01:{sec:02d}+06:00",
            "customer": _cust(),
            "account_id": "A-1",
            "amount": 1000,
            "biller_category": "ELECTRICITY",
        })

    # Send in scrambled order concurrently
    scrambled = list(reversed(events))
    with ThreadPoolExecutor(max_workers=20) as pool:
        resps = list(pool.map(lambda ev: requests.post(f"{live_server}/decide", json=ev, timeout=5), scrambled))

    assert all(res.status_code == 200 for res in resps)
    decisions = [res.json()["decision"] for res in resps]
    assert decisions.count("APPROVE") == 10
    assert decisions.count("DECLINE") == 10
    for res in resps:
        j = res.json()
        if j["decision"] == "DECLINE":
            assert j["reason_codes"] == ["INSUFFICIENT_FUNDS"]
            assert j["balance_after"] == 0


def test_bank_mechanics_hold_capacity_freeze_and_verdicts(live_server):
    # Rules:
    # 1. Hold if amount >= 20000 (stop: false)
    # 2. Decline & freeze if memo contains "scam" (stop: true)
    rules = {
        "version": "R-1",
        "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": [
            {
                "id": "R-HOLD",
                "priority": 10,
                "enabled": True,
                "text": "If the amount is 20000 Taka or more, then hold it for the analysts as a social engineering scam, and keep checking the rest.",
            },
            {
                "id": "R-FREEZE",
                "priority": 20,
                "enabled": True,
                "text": 'If the memo contains any of these, ignoring case: "scam", then decline it as mule activity, freeze the account, and don\'t check any further rules.',
            },
        ],
    }
    r = requests.post(
        f"{live_server}/decide",
        json=_start_event(sid="S-MECH", hold_cap=1, rules=rules),
        timeout=2,
    )
    assert r.status_code == 200

    # seq 2: INTERNAL transfer A-1 -> A-2 for 25000 -> HOLD (uses 1/1 capacity in hour 22)
    r2 = requests.post(
        f"{live_server}/decide",
        json={
            "session_id": "S-MECH",
            "seq": 2,
            "type": "TRANSFER",
            "ts": "2026-12-10T22:10:00+06:00",
            "received_at": "2026-12-10T22:10:00+06:00",
            "customer": _cust("C-1"),
            "account_id": "A-1",
            "amount": 25000,
            "rail": "INTERNAL",
            "device_id": "D-1",
            "geo": "Dhaka",
            "counterparty": {"account_id": "A-2", "bank": "ByteCity", "name": "C2", "first_seen": None},
            "memo": "gift",
        },
        timeout=2,
    )
    assert r2.status_code == 200
    j2 = r2.json()
    assert j2["decision"] == "HOLD"
    assert j2["balance_after"] == 75000

    # seq 3: another 25000 in hour 22 -> HOLD_CAPACITY_EXCEEDED -> becomes APPROVE!
    r3 = requests.post(
        f"{live_server}/decide",
        json={
            "session_id": "S-MECH",
            "seq": 3,
            "type": "TRANSFER",
            "ts": "2026-12-10T22:20:00+06:00",
            "received_at": "2026-12-10T22:20:00+06:00",
            "customer": _cust("C-1"),
            "account_id": "A-1",
            "amount": 25000,
            "rail": "NPSB",
            "device_id": "D-1",
            "geo": "Dhaka",
            "counterparty": {"account_id": "X-99", "bank": "EBL", "name": "BadGuy", "first_seen": None},
            "memo": "normal",
        },
        timeout=2,
    )
    assert r3.status_code == 200
    j3 = r3.json()
    assert j3["decision"] == "APPROVE"
    assert j3["reason_codes"] == ["HOLD_CAPACITY_EXCEEDED"]
    assert j3["matched_rules"] == ["R-HOLD"]
    assert j3["balance_after"] == 50000

    # seq 4: ANALYST_VERDICT LEGIT on seq 2 -> A-2 gets credited 25000 (50000 -> 75000)
    r4 = requests.post(
        f"{live_server}/decide",
        json={
            "session_id": "S-MECH",
            "seq": 4,
            "type": "ANALYST_VERDICT",
            "ts": "2026-12-10T22:25:00+06:00",
            "received_at": "2026-12-10T22:25:00+06:00",
            "ref_seq": 2,
            "verdict": "LEGIT",
        },
        timeout=2,
    )
    assert r4.status_code == 200 and r4.json()["decision"] == "ACK"

    # seq 5: ANALYST_VERDICT FRAUD on seq 3 (already APPROVED!) -> marks X-99 as confirmed_fraud
    r5 = requests.post(
        f"{live_server}/decide",
        json={
            "session_id": "S-MECH",
            "seq": 5,
            "type": "ANALYST_VERDICT",
            "ts": "2026-12-10T22:26:00+06:00",
            "received_at": "2026-12-10T22:26:00+06:00",
            "ref_seq": 3,
            "verdict": "FRAUD",
        },
        timeout=2,
    )
    assert r5.status_code == 200

    # seq 6: A-2 sends 10000 with memo "SCAM alert" -> triggers R-FREEZE (DECLINE + FREEZE)
    # Wait: R-HOLD doesn't match (10000 < 20000); R-FREEZE matches ("SCAM" ignoring case)
    r6 = requests.post(
        f"{live_server}/decide",
        json={
            "session_id": "S-MECH",
            "seq": 6,
            "type": "TRANSFER",
            "ts": "2026-12-10T23:05:00+06:00",
            "received_at": "2026-12-10T23:05:00+06:00",
            "customer": _cust("C-2"),
            "account_id": "A-2",
            "amount": 10000,
            "rail": "NPSB",
            "device_id": "D-2",
            "geo": "Dhaka",
            "counterparty": {"account_id": "X-99", "bank": "EBL", "name": "BadGuy", "first_seen": None},
            "memo": "SCAM alert",
        },
        timeout=2,
    )
    assert r6.status_code == 200
    j6 = r6.json()
    assert j6["decision"] == "DECLINE"
    assert j6["actions"] == [{"type": "FREEZE", "account_id": "A-2"}]
    assert j6["balance_after"] == 75000  # proves seq 4 LEGIT credited A-2!

    # seq 7: SALARY_CREDIT into frozen A-2 still credits!
    r7 = requests.post(
        f"{live_server}/decide",
        json={
            "session_id": "S-MECH",
            "seq": 7,
            "type": "SALARY_CREDIT",
            "ts": "2026-12-10T23:06:00+06:00",
            "received_at": "2026-12-10T23:06:00+06:00",
            "customer": _cust("C-2"),
            "account_id": "A-2",
            "amount": 5000,
            "source": "Employer",
        },
        timeout=2,
    )
    assert r7.status_code == 200
    assert r7.json()["decision"] == "APPROVE"
    assert r7.json()["balance_after"] == 80000

    # seq 8: Subsequent money-out from frozen A-2 -> DECLINE ACCOUNT_FROZEN
    r8 = requests.post(
        f"{live_server}/decide",
        json={
            "session_id": "S-MECH",
            "seq": 8,
            "type": "BILL_PAY",
            "ts": "2026-12-10T23:07:00+06:00",
            "received_at": "2026-12-10T23:07:00+06:00",
            "customer": _cust("C-2"),
            "account_id": "A-2",
            "amount": 100,
            "biller_category": "GAS",
        },
        timeout=2,
    )
    assert r8.status_code == 200
    assert r8.json()["decision"] == "DECLINE"
    assert r8.json()["reason_codes"] == ["ACCOUNT_FROZEN"]
    assert r8.json()["balance_after"] == 80000


def test_operators_types_and_features_edge_cases():
    # Type strictness: bool vs int, missing fact with neq/not_in, contains_any NFC Bangla
    assert eval_condition({"fact": "counterparty.is_new", "op": "eq", "value": 1}, {"counterparty.is_new": True}) is False
    assert eval_condition({"fact": "counterparty.is_new", "op": "neq", "value": 1}, {"counterparty.is_new": True}) is False
    assert eval_condition({"fact": "event.memo", "op": "neq", "value": "x"}, {"event.memo": None}) is False
    assert eval_condition({"not": {"fact": "event.memo", "op": "neq", "value": "x"}}, {"event.memo": None}) is True
    assert eval_condition({"fact": "event.memo", "op": "in", "value": []}, {"event.memo": "hi"}) is False
    assert eval_condition({"fact": "event.memo", "op": "not_in", "value": []}, {"event.memo": "hi"}) is True
    assert eval_condition({"fact": "event.memo", "op": "not_in", "value": []}, {"event.memo": None}) is False
    # NFC normalization + lower-case + empty-string match
    assert eval_condition({"fact": "event.memo", "op": "contains_any", "value": ["টাকা"]}, {"event.memo": "দ্রুত টাকা"}) is True
    assert eval_condition({"fact": "event.memo", "op": "contains_any", "value": [""]}, {"event.memo": ""}) is True
    assert eval_condition({"fact": "event.amount", "op": "contains_any", "value": ["10"]}, {"event.amount": 100}) is False


def test_gemini_compiler_with_mock_api():
    fake_gemini_response = {
        "candidates": [
            {
                "content": {
                    "parts": [
                        {
                            "text": json.dumps({
                                "rules": [
                                    {
                                        "id": "R-G1",
                                        "when": {"fact": "unknown.risk_score", "op": "gt", "value": 80},
                                        "then": {"decision": "HOLD", "reason": "MULE_ACTIVITY", "freeze": False},
                                        "stop": False,
                                    }
                                ]
                            })
                        }
                    ]
                }
            }
        ]
    }

    class _MockResp:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return json.dumps(fake_gemini_response).encode("utf-8")

    comp = RuleCompiler(api_key="test-key")
    with patch("urllib.request.urlopen", return_value=_MockResp()) as m_open:
        compiled = comp.compile_ruleset({
            "version": "V1",
            "default": {"decision": "APPROVE", "reason": "NONE"},
            "rules": [
                {
                    "id": "R-G1",
                    "priority": 10,
                    "enabled": True,
                    "text": "If the risk score is more than 80, hold it for the analysts as mule activity, and keep checking the rest.",
                }
            ],
        })
        assert m_open.call_count == 1
        assert compiled[0]["when"] == {"fact": "unknown.risk_score", "op": "gt", "value": 80}

        # Second call with same rule text hits cache (no second HTTP call)
        compiled2 = comp.compile_ruleset({
            "version": "V2",
            "default": {"decision": "APPROVE", "reason": "NONE"},
            "rules": [
                {
                    "id": "R-G1-RENAMED",
                    "priority": 5,
                    "enabled": True,
                    "text": "If the risk score is more than 80, hold it for the analysts as mule activity, and keep checking the rest.",
                }
            ],
        })
        assert m_open.call_count == 1
        assert compiled2[0]["id"] == "R-G1-RENAMED"


def test_gemini_hallucinated_keyword_recovery():
    # Gemini returns misspelled f.agent_count_90m instead of f.agents_90m -> recovered via deterministic cross-check
    fake_gemini_response = {
        "candidates": [
            {
                "content": {
                    "parts": [
                        {
                            "text": json.dumps({
                                "rules": [
                                    {
                                        "id": "R-AG",
                                        "when": {"fact": "f.agent_count_90m", "op": "gte", "value": 3},
                                        "then": {"decision": "HOLD", "reason": "MULE_ACTIVITY", "freeze": False},
                                        "stop": False,
                                    }
                                ]
                            })
                        }
                    ]
                }
            }
        ]
    }

    class _MockResp:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return json.dumps(fake_gemini_response).encode("utf-8")

    comp = RuleCompiler(api_key="test-key")
    with patch("urllib.request.urlopen", return_value=_MockResp()):
        compiled = comp.compile_ruleset({
            "version": "V1",
            "default": {"decision": "APPROVE", "reason": "NONE"},
            "rules": [
                {
                    "id": "R-AG",
                    "priority": 10,
                    "enabled": True,
                    "text": "If the number of different agent IDs among the earlier MFS cash-outs of the same account in the 90 minutes before this one, counting this cash-out too when it qualifies, is 3 or more, hold it for the analysts as mule activity, and keep checking the rest.",
                }
            ],
        })
        assert compiled[0]["when"] == {"fact": "f.agents_90m", "op": "gte", "value": 3}
