"""Tests for all 49 features, 8 built-in facts, 422 handling, priority tie-breaking, and isolation."""

import threading
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import requests

from night_watch.compiler import CompilationError, RuleCompiler, compile_rule_deterministic
from night_watch.engine import AccountState, HistoryRecord, compute_fact_value
from night_watch.keywords import BUILTIN_FACTS, FEATURES
from night_watch.server import create_server

DHAKA = timezone(timedelta(hours=6))


def _dt(s: str):
    dt = datetime.fromisoformat(s).astimezone(DHAKA)
    return int(dt.timestamp()), dt


def _cust(cid="C-1", avg=30000, home="Dhaka"):
    return {
        "id": cid,
        "segment": "SALARIED",
        "age_band": "26-35",
        "account_age_days": 400,
        "last_active_days": 5,
        "avg_monthly_out": avg,
        "home_geo": home,
    }


def _rec(seq: int, ts: str, ev_type: str, **extra) -> HistoryRecord:
    ep, dt = _dt(ts)
    ev = {"session_id": "S", "seq": seq, "type": ev_type, "ts": ts, "received_at": ts, **extra}
    return HistoryRecord(seq=seq, epoch=ep, dt=dt, event=ev)


def test_all_builtin_facts_and_features_evaluated():
    accounts = {"A-1": AccountState("A-1", "C-1", 42000)}
    confirmed_fraud = {"X-BAD"}

    history = [
        _rec(2, "2026-12-10T22:00:00+06:00", "LOGIN", customer=_cust(), device_id="D-1", geo="Dhaka", success=False),
        _rec(3, "2026-12-10T22:10:00+06:00", "LOGIN", customer=_cust(), device_id="D-2", geo="Dhaka", success=True),
        _rec(4, "2026-12-10T22:15:00+06:00", "SIM_SWAP", customer=_cust()),
        _rec(5, "2026-12-10T22:20:00+06:00", "DEVICE_CHANGE", customer=_cust(), old_device_id="D-1", new_device_id="D-3"),
        _rec(6, "2026-12-10T22:25:00+06:00", "PASSWORD_RESET", customer=_cust(), device_id="D-3", method="CALL_CENTER"),
        _rec(7, "2026-12-10T22:30:00+06:00", "BENEFICIARY_ADD", customer=_cust(), beneficiary={"account_id": "X-NEW", "bank": "EBL", "name": "N"}),
        _rec(8, "2026-12-10T22:40:00+06:00", "MFS_CASHOUT", customer=_cust(), account_id="A-1", amount=12000, agent_id="AG-1", geo="Dhaka", memo="cash1"),
        _rec(9, "2026-12-10T22:42:00+06:00", "CARD_TXN", customer=_cust(), account_id="A-1", amount=50, card_id="CARD-1", entry_mode="ONLINE", merchant={"id": "M1", "category": "GROCERY", "country": "BD"}),
        _rec(10, "2026-12-10T22:45:00+06:00", "BILL_PAY", customer=_cust(), account_id="A-1", amount=500, biller_category="GAS"),
        _rec(11, "2026-12-10T22:50:00+06:00", "TRANSFER", customer=_cust("C-2"), account_id="A-2", amount=2000, rail="NPSB", device_id="D-1", geo="Dhaka", counterparty={"account_id": "X-NEW", "bank": "EBL", "name": "N", "first_seen": None}, memo="m1"),
        _rec(12, "2026-12-10T22:55:00+06:00", "TRANSFER", customer=_cust(), account_id="A-1", amount=3000, rail="NPSB", device_id="D-3", geo="Dhaka", counterparty={"account_id": "X-NEW", "bank": "EBL", "name": "N", "first_seen": None}, memo=None),
    ]

    curr_ts = "2026-12-10T23:00:00+06:00"
    curr_ep, curr_dt = _dt(curr_ts)
    curr_transfer = {
        "session_id": "S",
        "seq": 13,
        "type": "TRANSFER",
        "ts": curr_ts,
        "received_at": curr_ts,
        "customer": _cust(),
        "account_id": "A-1",
        "amount": 1500,
        "rail": "NPSB",
        "device_id": "D-3",
        "geo": "Sylhet",
        "counterparty": {"account_id": "X-NEW", "bank": "EBL", "name": "N", "first_seen": "2026-12-05"},
        "memo": "rent",
    }

    def gf(name):
        return compute_fact_value(name, curr_transfer, curr_ep, curr_dt, accounts, confirmed_fraud, history)

    # All 8 built-in facts
    assert gf("account.balance") == 42000
    assert gf("txn.hour") == 23
    assert gf("txn.geo_is_home") is False
    assert gf("txn.amount_pct_of_monthly_avg") == 5
    assert gf("counterparty.is_new") is False
    assert gf("counterparty.first_seen_days") == 5
    assert gf("counterparty.confirmed_fraud") is False
    assert gf("counterparty.mins_since_beneficiary_add") == 30

    # Keyed features check
    assert gf("f.agents_90m") == 1
    assert gf("f.bills_20m") == 1
    assert gf("f.card_30m") is None  # curr_transfer has no card_id!
    assert gf("f.cash_count_60m") == 1
    assert gf("f.cash_max_45m") == 12000
    assert gf("f.cashouts_10m") == 0
    assert gf("f.cp_senders_30m") == 2  # A-2 (seq 11) and A-1 (seq 12 + current seq 13 -> still A-1, A-2 = 2!)
    assert gf("f.payers_60m") == 2  # A-2 and A-1 (current excluded)
    assert gf("f.cust_amt_60m") == 3000  # LOGIN at 22:00/22:10 have no amount -> skipped; TRANSFER seq 12 = 3000
    assert gf("f.dev_big_60m") == 0  # seq 8 was on missing device_id (MFS_CASHOUT has no device_id); seq 12 was 3000 < 10000
    assert gf("f.dev_people_60m") == 1  # seq 12 on D-3 by C-1
    assert gf("f.devices_60m") == 2  # D-1 and D-2
    assert gf("f.failed_logins_60m") == 1
    assert gf("f.failed_logins_45m") == 0
    assert gf("f.last_memo") is None  # latest earlier transfer (seq 12) had memo=None!
    assert gf("f.last_out_memo") is None  # latest earlier transfer/cashout (seq 12) had memo=None!
    assert gf("f.last_reset_method") == "CALL_CENTER"
    assert gf("f.new_device") == "D-3"
    assert gf("f.mins_since_device_change") == 40
    assert gf("f.mins_since_fail") == 60
    assert gf("f.mins_since_login") == 50
    assert gf("f.mins_since_out") == 5
    assert gf("f.mins_since_reset") == 35
    assert gf("f.mins_since_sim_swap") == 45
    assert gf("f.out_cnt_60m") == 4  # seq 8, 9, 10, 12
    assert gf("f.out_count_15m") == 2  # seq 10 (22:45 -> 15m inclusive!), seq 12 (22:55)
    assert gf("f.out_new_sum_90m") == 3000  # seq 12 had first_seen=None
    assert gf("f.out_sum_60m") == 15550  # 12000 + 50 + 500 + 3000
    assert gf("f.out_sum_30m") == 15550  # 12000 (22:40) + 50 + 500 + 3000
    assert gf("f.out_sum_30m_inc") == 17050  # 15550 + 1500
    assert gf("f.tr_max_60m") == 3000

    # Verify card features on CARD_TXN
    curr_card = {
        "session_id": "S",
        "seq": 13,
        "type": "CARD_TXN",
        "ts": curr_ts,
        "received_at": curr_ts,
        "customer": _cust(),
        "account_id": "A-1",
        "amount": 200,
        "card_id": "CARD-1",
        "entry_mode": "POS",
        "merchant": {"id": "M2", "category": "FUEL", "country": "BD"},
    }
    assert compute_fact_value("f.card_30m", curr_card, curr_ep, curr_dt, accounts, confirmed_fraud, history) == 1
    assert compute_fact_value("f.small_card_10m", curr_card, curr_ep, curr_dt, accounts, confirmed_fraud, history) == 0  # 22:42 is 18m ago
    assert compute_fact_value("f.card_max_120m", curr_card, curr_ep, curr_dt, accounts, confirmed_fraud, history) == 200
    assert compute_fact_value("f.card_max_30m", curr_card, curr_ep, curr_dt, accounts, confirmed_fraud, history) == 50

    assert len(BUILTIN_FACTS) == 8
    assert len(FEATURES) == 49


def test_422_compilation_failed_and_isolation_and_tiebreak():
    class _SelectiveFailCompiler(RuleCompiler):
        def compile_ruleset(self, ruleset):
            if ruleset.get("version") == "BAD":
                raise CompilationError("bad")
            return super().compile_ruleset(ruleset)

    server = create_server(host="127.0.0.1", port=0, compiler=_SelectiveFailCompiler(api_key=""))
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    url = f"http://127.0.0.1:{port}/decide"

    try:
        # Session A fails SESSION_START compilation -> 422, uses default DECLINE
        start_bad = {
            "session_id": "S-BAD",
            "seq": 1,
            "type": "SESSION_START",
            "ts": "2026-12-10T22:00:00+06:00",
            "received_at": "2026-12-10T22:00:00+06:00",
            "config": {
                "night_start": "2026-12-10T22:00:00+06:00",
                "night_end": "2026-12-11T04:00:00+06:00",
                "hold_capacity_per_hour": 5,
                "gap_timeout_ms": 200,
                "accounts": [{"account_id": "A-1", "customer_id": "C-1", "balance": 50000}],
                "rules": {"version": "BAD", "default": {"decision": "HOLD", "reason": "MULE_ACTIVITY"}, "rules": []},
            },
        }
        r = requests.post(url, json=start_bad, timeout=2)
        assert r.status_code == 422 and r.json() == {"error": "COMPILATION_FAILED"}
        # Duplicate gets same 422
        r_dup = requests.post(url, json=start_bad, timeout=2)
        assert r_dup.status_code == 422 and r_dup.json() == {"error": "COMPILATION_FAILED"}

        # seq=2 reaches rule engine with no rules -> gets default HOLD
        r2 = requests.post(
            url,
            json={
                "session_id": "S-BAD",
                "seq": 2,
                "type": "BILL_PAY",
                "ts": "2026-12-10T22:05:00+06:00",
                "received_at": "2026-12-10T22:05:00+06:00",
                "customer": _cust(),
                "account_id": "A-1",
                "amount": 1000,
                "biller_category": "GAS",
            },
            timeout=2,
        )
        assert r2.status_code == 200
        assert r2.json()["decision"] == "HOLD"
        assert r2.json()["reason_codes"] == ["MULE_ACTIVITY"]

        # Session B tests priority tie-breaking and disabled rule fact omission
        start_b = {
            "session_id": "S-TIE",
            "seq": 1,
            "type": "SESSION_START",
            "ts": "2026-12-10T22:00:00+06:00",
            "received_at": "2026-12-10T22:00:00+06:00",
            "config": {
                "night_start": "2026-12-10T22:00:00+06:00",
                "night_end": "2026-12-11T04:00:00+06:00",
                "hold_capacity_per_hour": 5,
                "gap_timeout_ms": 200,
                "accounts": [{"account_id": "A-1", "customer_id": "C-1", "balance": 50000}],
                "rules": {
                    "version": "R-TIE",
                    "default": {"decision": "APPROVE", "reason": "NONE"},
                    "rules": [
                        {
                            "id": "R-B",
                            "priority": 10,
                            "enabled": True,
                            "text": "If the amount is 100 Taka or more, then hold it for the analysts as card testing, and keep checking the rest.",
                        },
                        {
                            "id": "R-A",
                            "priority": 10,
                            "enabled": True,
                            "text": "If the customer is aged 60 or more, then decline it as a dormant reactivation, and keep checking the rest.",
                        },
                        {
                            "id": "R-DIS",
                            "priority": 1,
                            "enabled": False,
                            "text": "If the customer's SIM was swapped 60 minutes ago or less, then decline it as an account takeover, and don't check any further rules.",
                        },
                    ],
                },
            },
        }
        rb1 = requests.post(url, json=start_b, timeout=2)
        assert rb1.status_code == 200

        rb2 = requests.post(
            url,
            json={
                "session_id": "S-TIE",
                "seq": 2,
                "type": "BILL_PAY",
                "ts": "2026-12-10T22:05:00+06:00",
                "received_at": "2026-12-10T22:05:00+06:00",
                "customer": {**_cust(), "age_band": "60+"},
                "account_id": "A-1",
                "amount": 500,
                "biller_category": "GAS",
            },
            timeout=2,
        )
        assert rb2.status_code == 200
        jb2 = rb2.json()
        # R-A comes before R-B in code-point tiebreak; DECLINE > HOLD; disabled R-DIS fact not echoed
        assert jb2["matched_rules"] == ["R-A", "R-B"]
        assert jb2["decision"] == "DECLINE"
        assert jb2["reason_codes"] == ["DORMANT_REACTIVATION", "CARD_TESTING"]
        assert jb2["facts"] == {}

        # Failed RULES_UPDATE (seq=3) preserves previous ruleset
        ru_bad = {
            "session_id": "S-TIE",
            "seq": 3,
            "type": "RULES_UPDATE",
            "ts": "2026-12-10T22:06:00+06:00",
            "received_at": "2026-12-10T22:06:00+06:00",
            "rules": {"version": "BAD", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": []},
        }
        r_ru = requests.post(url, json=ru_bad, timeout=2)
        assert r_ru.status_code == 422

        rb4 = requests.post(
            url,
            json={
                "session_id": "S-TIE",
                "seq": 4,
                "type": "BILL_PAY",
                "ts": "2026-12-10T22:07:00+06:00",
                "received_at": "2026-12-10T22:07:00+06:00",
                "customer": _cust(),
                "account_id": "A-1",
                "amount": 500,
                "biller_category": "GAS",
            },
            timeout=2,
        )
        assert rb4.status_code == 200
        assert rb4.json()["matched_rules"] == ["R-B"]
    finally:
        server.shutdown()
        server.server_close()


def test_deterministic_compiler_section_1_7_edge_cases():
    r1 = compile_rule_deterministic({
        "id": "R-1",
        "text": 'If it is not the case that the memo is missing or null, hold it for the analysts as a social engineering scam, and keep checking the rest.',
    })
    assert r1["when"] == {"not": {"fact": "event.memo", "op": "is_missing"}}

    r2 = compile_rule_deterministic({
        "id": "R-2",
        "text": 'If whether the payee is new equals the number 1, approve it with no fraud reason, and don\'t check any further rules.',
    })
    assert r2["when"] == {"fact": "counterparty.is_new", "op": "eq", "value": 1}

    r3 = compile_rule_deterministic({
        "id": "R-3",
        "text": 'If the merchant\'s country is none of these: "BD", decline it as card testing, and don\'t check any further rules.',
    })
    assert r3["when"] == {"fact": "event.merchant.country", "op": "not_in", "value": ["BD"]}
