#!/usr/bin/env python3
"""
Replay Night_Watch_Stress_Test.json against a local Night Watch API.
Uses only the Python standard library.
"""
import concurrent.futures
import json
import sys
import time
import urllib.error
import urllib.request

BASE_URL = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "http://127.0.0.1:8000"
FIXTURE = sys.argv[2] if len(sys.argv) > 2 else "Night_Watch_Stress_Test.json"
URL = BASE_URL + "/decide"

with open(FIXTURE, "r", encoding="utf-8") as f:
    case = json.load(f)

events = {e["seq"]: e for e in case["deliveries"]}
first_responses = {}
failures = []

def post_event(event):
    data = json.dumps(event, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(URL, data=data, headers={"Content-Type":"application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=8) as response:
            raw = response.read().decode("utf-8")
            try:
                body = json.loads(raw)
            except json.JSONDecodeError:
                body = raw
            return response.status, body
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8")
        try:
            body = json.loads(raw)
        except json.JSONDecodeError:
            body = raw
        return exc.code, body

def report(seq, status, body, duplicate=False):
    tag = "DUPLICATE " if duplicate else ""
    print(f"{tag}seq={seq:>2} HTTP {status}  {json.dumps(body, ensure_ascii=False, sort_keys=True)}")
    if duplicate:
        original = first_responses.get(seq)
        if original == (status, body):
            print(f"  PASS: duplicate seq {seq} exactly matches its first response")
        else:
            failures.append(f"duplicate seq {seq} differs from first response")
            print(f"  FAIL: duplicate seq {seq} differs from its first response")
    else:
        first_responses[seq] = (status, body)

print(f"Target: {URL}")
health_req = urllib.request.Request(BASE_URL + "/health", method="GET")
try:
    with urllib.request.urlopen(health_req, timeout=8) as r:
        print("GET /health:", r.status, r.read().decode("utf-8"))
except Exception as exc:
    raise SystemExit(f"Health check failed: {exc}")

for wave in case["waves"]:
    kind = wave["kind"]
    order = wave["order"]
    if kind == "seq":
        seq = order[0]
        status, body = post_event(events[seq])
        report(seq, status, body)
    elif kind == "ooo":
        first, second = order
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            first_future = pool.submit(post_event, events[first])
            time.sleep(wave.get("stagger_ms", 40) / 1000.0)
            second_status, second_body = post_event(events[second])
            first_status, first_body = first_future.result(timeout=8)
        report(first, first_status, first_body)
        report(second, second_status, second_body)
    elif kind == "duplicate":
        seq = order[0]
        status, body = post_event(events[seq])
        report(seq, status, body, duplicate=True)
    else:
        raise ValueError(f"Unknown wave kind: {kind}")

print("\\nReplay finished.")
if failures:
    print("FAILURES:")
    for item in failures:
        print(" -", item)
    raise SystemExit(1)
print("No duplicate-idempotency mismatch detected.")
print("Compare the decision checkpoints in the JSON fixture for semantic correctness.")
