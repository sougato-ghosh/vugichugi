#!/usr/bin/env python3
"""Replay copilot_data.json against a Night Watch API with 9-dimension scoring (§11)."""

from __future__ import annotations

import json
import sys
import time
import urllib.error
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from scoring import GraderScoreboard


def _dim_for(label: str, key: str, expected_status: int) -> str:
    if expected_status in (400,) or "unknown session" in label:
        return "Validation"
    if expected_status == 409 or "duplicate" in label or "mismatch" in label:
        return "Idempotency"
    if "out-of-order" in label:
        return "Out-of-order handling"
    if key == "facts":
        return "Facts & features"
    if key in ("balance_after", "actions"):
        return "Ledger"
    if key in ("decision", "reason_codes", "matched_rules"):
        return "Rule engine"
    return "Ledger"


def main() -> int:
    if len(sys.argv) != 3:
        print(f"Usage: {sys.argv[0]} <ip-or-base-url> <test-json>")
        return 2

    host = sys.argv[1].rstrip("/")
    if not host.startswith(("http://", "https://")):
        host = "http://" + host
    fixture_path = sys.argv[2]

    case = json.loads(Path(fixture_path).read_text(encoding="utf-8"))
    run_id = uuid.uuid4().hex[:6]
    for d in case["deliveries"]:
        ev = d.get("event")
        if isinstance(ev, dict) and isinstance(ev.get("session_id"), str):
            ev["session_id"] = f"{ev['session_id']}-{run_id}"
    url = host + case.get("endpoint", "/decide")
    sb = GraderScoreboard(f"copilot_test.py ({Path(fixture_path).name})")

    def call(d: dict):
        time.sleep(d.get("delay_ms", 0) / 1000.0)
        req = urllib.request.Request(
            url,
            data=json.dumps(d["event"]).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        t0 = time.monotonic()
        try:
            with urllib.request.urlopen(req, timeout=8) as r:
                sb.record_latency(time.monotonic() - t0)
                return d, r.status, json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            sb.record_latency(time.monotonic() - t0)
            return d, e.code, json.loads(e.read().decode("utf-8"))

    ds = case["deliveries"]
    i = 0
    while i < len(ds):
        g = ds[i].get("parallel_group")
        if g:
            batch = []
            while i < len(ds) and ds[i].get("parallel_group") == g:
                batch.append(ds[i])
                i += 1
            with ThreadPoolExecutor(max_workers=len(batch)) as ex:
                results = list(ex.map(call, batch))
        else:
            results = [call(ds[i])]
            i += 1

        for d, st, body in results:
            lbl = d["label"]
            exp_st = d["expected_status"]
            sb.check(_dim_for(lbl, "status", exp_st), f"{lbl} status", st, exp_st)
            for k, v in d["expected_subset"].items():
                if k == "facts" and isinstance(v, dict):
                    for fk, fv in v.items():
                        sb.check("Facts & features", f"{lbl} facts.{fk}", body.get("facts", {}).get(fk), fv)
                else:
                    sb.check(_dim_for(lbl, k, exp_st), f"{lbl} {k}", body.get(k), v)

    return sb.print_report()


if __name__ == "__main__":
    raise SystemExit(main())
