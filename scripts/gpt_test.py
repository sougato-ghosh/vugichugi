#!/usr/bin/env python3
"""Replay gpt_data.json against a Night Watch API with 9-dimension scoring (§11)."""

from __future__ import annotations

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
FIXTURE = sys.argv[2] if len(sys.argv) > 2 else str(Path(__file__).resolve().parent / "gpt_data.json")
if not BASE_URL.startswith(("http://", "https://")):
    BASE_URL = "http://" + BASE_URL
URL = BASE_URL + "/decide"


def post_event(event: dict, sb: GraderScoreboard) -> tuple[int, dict]:
    data = json.dumps(event, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(URL, data=data, headers={"Content-Type": "application/json"}, method="POST")
    t0 = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=8) as response:
            sb.record_latency(time.monotonic() - t0)
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        sb.record_latency(time.monotonic() - t0)
        return exc.code, json.loads(exc.read().decode("utf-8"))


def main() -> int:
    case = json.loads(Path(FIXTURE).read_text(encoding="utf-8"))
    run_id = uuid.uuid4().hex[:6]
    for ev in case["deliveries"]:
        if "session_id" in ev:
            ev["session_id"] = f"{ev['session_id']}-{run_id}"
    events = {e["seq"]: e for e in case["deliveries"]}
    sb = GraderScoreboard(f"gpt_test.py ({Path(FIXTURE).name})")

    # Health readiness
    with urllib.request.urlopen(urllib.request.Request(BASE_URL + "/health", method="GET"), timeout=8) as r:
        sb.check("Validation", "GET /health status", r.status, 200)
        sb.check("Validation", "GET /health body", json.loads(r.read().decode("utf-8")), {"status": "ok"})

    responses: dict[int, tuple[int, dict]] = {}

    for wave in case["waves"]:
        kind = wave["kind"]
        order = wave["order"]
        if kind == "seq":
            seq = order[0]
            responses[seq] = post_event(events[seq], sb)
        elif kind == "ooo":
            first, second = order
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                fut1 = pool.submit(post_event, events[first], sb)
                time.sleep(wave.get("stagger_ms", 40) / 1000.0)
                r2 = post_event(events[second], sb)
                r1 = fut1.result(timeout=8)
            responses[first] = r1
            responses[second] = r2
            sb.check("Out-of-order handling", f"ooo seq={first} status", r1[0], 200)
            sb.check("Out-of-order handling", f"ooo seq={second} status", r2[0], 200)
        elif kind == "duplicate":
            seq = order[0]
            dup = post_event(events[seq], sb)
            sb.check("Idempotency", f"duplicate seq={seq} status", dup[0], responses[seq][0])
            sb.check("Idempotency", f"duplicate seq={seq} body", dup[1], responses[seq][1])

    # Grade all semantic checkpoints from gpt_data.json
    def chk(seq: int, dim: str, field: str, expected):
        st, body = responses[seq]
        sb.check(dim, f"seq={seq} status", st, 200)
        sb.check(dim, f"seq={seq} {field}", body.get(field), expected)

    def chk_fact(seq: int, fname: str, expected):
        sb.check("Facts & features", f"seq={seq} {fname}", responses[seq][1].get("facts", {}).get(fname), expected)

    chk(7, "Rule engine", "decision", "HOLD")
    chk(7, "Rule engine", "reason_codes", ["ACCOUNT_TAKEOVER"])
    chk(7, "Rule engine", "matched_rules", ["R-ATO-NESTED-03"])
    chk(7, "Ledger", "balance_after", 50000)
    chk_fact(7, "f.failed_logins_45m", 2)
    chk_fact(7, "f.mins_since_sim_swap", 7)
    chk_fact(7, "counterparty.is_new", True)
    chk_fact(7, "f.out_count_10m", 0)
    chk_fact(7, "counterparty.confirmed_fraud", False)

    chk(8, "Ledger", "decision", "APPROVE")
    chk(8, "Ledger", "reason_codes", ["HOLD_CAPACITY_EXCEEDED"])
    chk(8, "Rule engine", "matched_rules", ["R-ATO-NESTED-03"])
    chk(8, "Ledger", "balance_after", 45000)
    chk_fact(8, "f.out_count_10m", 1)

    chk(10, "Rule engine", "decision", "DECLINE")
    chk(10, "Rule engine", "reason_codes", ["MULE_ACTIVITY"])
    chk(10, "Rule engine", "matched_rules", ["R-CONFIRMED-01"])
    chk(10, "Ledger", "actions", [{"type": "FREEZE", "account_id": "A-100"}])
    chk(10, "Ledger", "balance_after", 95000)
    chk_fact(10, "counterparty.confirmed_fraud", True)

    chk(11, "Ledger", "decision", "DECLINE")
    chk(11, "Ledger", "reason_codes", ["ACCOUNT_FROZEN"])
    chk(11, "Ledger", "balance_after", 95000)

    chk(12, "Ledger", "decision", "APPROVE")
    chk(12, "Ledger", "balance_after", 105000)

    chk(15, "Ledger", "balance_after", 49000)
    chk_fact(15, "f.last_out_memo", None)
    chk_fact(15, "counterparty.mins_since_beneficiary_add", 1)

    chk(16, "Rule engine", "decision", "DECLINE")
    chk(16, "Rule engine", "reason_codes", ["SOCIAL_ENGINEERING_SCAM"])
    chk(16, "Rule engine", "matched_rules", ["R-MEMO-01"])
    chk_fact(16, "f.last_out_memo", "URGENT gift")

    chk(20, "Rule engine", "decision", "HOLD")
    chk(20, "Rule engine", "reason_codes", ["CARD_TESTING"])
    chk(20, "Rule engine", "matched_rules", ["R-CARD-02"])
    chk(20, "Ledger", "balance_after", 48670)
    chk_fact(20, "f.small_card_10m", 3)

    chk(24, "Ledger", "decision", "APPROVE")
    chk(24, "Ledger", "reason_codes", ["HOLD_CAPACITY_EXCEEDED"])
    chk(24, "Rule engine", "matched_rules", ["R-AGENTS-03"])
    chk_fact(24, "f.agents_90m", 3)

    chk(26, "Ledger", "balance_after", 42670)
    chk(28, "Ledger", "balance_after", 110000)
    chk(29, "Ledger", "decision", "DECLINE")
    chk(29, "Ledger", "reason_codes", ["ACCOUNT_FROZEN"])
    chk(30, "Isolation", "decision", "ACK")

    # Taka saved on fraud events in STRESS-NIGHT-001 (seq 7 held 50000, seq 10 declined 1000, seq 16 declined 1000)
    fraud_amt = 0
    for fseq in (7, 10, 16):
        if responses[fseq][1].get("decision") in ("HOLD", "DECLINE"):
            fraud_amt += events[fseq]["amount"]
    sb.add_taka_night(fraud_held_or_declined=fraud_amt, legit_held_or_declined=0, ref_saved=52000.0)

    return sb.print_report()


if __name__ == "__main__":
    raise SystemExit(main())
