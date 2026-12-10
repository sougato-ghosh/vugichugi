"""End-to-end test replaying Night_Watch_Night_0.json over HTTP with out-of-order waves."""

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

from night_watch.compiler import RuleCompiler, compile_rule_deterministic
from night_watch.server import create_server


NIGHT_0_PATH = Path(__file__).resolve().parent.parent / "problem_set" / "Night_Watch_Night_0.json"


def _assert_response_matches(actual: dict, expected: dict, is_money: bool) -> None:
    for key in ("decision", "reason_codes", "matched_rules", "actions"):
        assert actual.get(key) == expected.get(key), f"Mismatch on {key}: {actual} vs {expected}"
    if "balance_after" in expected:
        assert actual.get("balance_after") == expected["balance_after"]
    if "facts" in expected:
        assert actual.get("facts") == expected["facts"]
    if is_money:
        assert isinstance(actual.get("explanation"), str) and len(actual["explanation"]) > 0


def test_night_0_deterministic_rules_match_spec():
    data = json.loads(NIGHT_0_PATH.read_text(encoding="utf-8"))
    # seq 1 R-ATO-02
    r1 = data["deliveries"][0]["event"]["config"]["rules"]["rules"][0]
    c1 = compile_rule_deterministic(r1)
    assert c1 == {
        "id": "R-ATO-02",
        "when": {
            "all": [
                {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
                {"fact": "counterparty.is_new", "op": "eq", "value": True},
                {
                    "any": [
                        {"fact": "event.amount", "op": "gte", "value": 50000},
                        {"fact": "f.out_count_10m", "op": "gte", "value": 1},
                    ]
                },
            ]
        },
        "then": {"decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "freeze": True},
        "stop": True,
    }

    # seq 5 R-ATO-02 and R-ATO-03
    r2_rules = data["deliveries"][4]["event"]["rules"]["rules"]
    c2_0 = compile_rule_deterministic(r2_rules[0])
    assert c2_0 == c1
    c2_1 = compile_rule_deterministic(r2_rules[1])
    assert c2_1 == {
        "id": "R-ATO-03",
        "when": {
            "all": [
                {"fact": "f.failed_logins_45m", "op": "gte", "value": 2},
                {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
            ]
        },
        "then": {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER", "freeze": False},
        "stop": False,
    }


def test_night_0_http_replay_with_ooo_wave():
    data = json.loads(NIGHT_0_PATH.read_text(encoding="utf-8"))
    deliveries = data["deliveries"]

    server = create_server(host="127.0.0.1", port=0, compiler=RuleCompiler(api_key=""))
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    base_url = f"http://127.0.0.1:{port}"

    try:
        # Health check
        h = requests.get(f"{base_url}/health", timeout=2)
        assert h.status_code == 200
        assert h.json() == {"status": "ok"}

        # Deliver seq 1, 2 sequentially; wave [seq 4, seq 3] concurrently; then seq 5, 6, 7
        i = 0
        while i < len(deliveries):
            d = deliveries[i]
            if d["wave"] == "ooo":
                block_id = d["block"]
                wave_items = []
                while i < len(deliveries) and deliveries[i].get("wave") == "ooo" and deliveries[i].get("block") == block_id:
                    wave_items.append(deliveries[i])
                    i += 1

                def _send(item, delay):
                    time.sleep(delay)
                    return requests.post(f"{base_url}/decide", json=item["event"], timeout=5)

                with ThreadPoolExecutor(max_workers=len(wave_items)) as pool:
                    futures = [pool.submit(_send, item, idx * 0.04) for idx, item in enumerate(wave_items)]
                    responses = [f.result() for f in futures]

                for item, resp in zip(wave_items, responses):
                    assert resp.status_code == item["status"]
                    _assert_response_matches(resp.json(), item["body"], is_money=False)
            else:
                resp = requests.post(f"{base_url}/decide", json=d["event"], timeout=5)
                assert resp.status_code == d["status"]
                is_money = d["event"]["type"] in ("TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY", "SALARY_CREDIT", "REMITTANCE_IN")
                _assert_response_matches(resp.json(), d["body"], is_money=is_money)
                i += 1
    finally:
        server.shutdown()
        server.server_close()
