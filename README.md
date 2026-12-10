# Night Watch — Real-Time Fraud Rule Engine

Byte City AI Hackathon (RUET CSE Fest 2K27 — Mission 01) solution in pure Python standard library.

## Architecture

- **`night_watch/server.py` / `main.py`**: Multi-threaded HTTP/1.1 service (`ThreadingHTTPServer`) exposing `GET /health` and `POST /decide`. Zero external runtime dependencies.
- **`night_watch/compiler.py`**: Gemini-first natural-English rule compiler (`GEMINI_API_KEY`, default `gemini-2.5-flash`) using structured JSON output, AST validation, thread-safe rule-text caching, and a deterministic §1.7 parser fallback.
- **`night_watch/session.py`**: Per-session isolated state (`threading.Condition`), out-of-order `seq` buffering with `gap_timeout_ms` (1500 ms), `STALE_SEQ` / `PAYLOAD_MISMATCH` handling, idempotency cache, and strict sequential money/history processing.
- **`night_watch/engine.py` & `night_watch/keywords.py`**: Full Keyword Table (15 event types, 36 `event.*` fields, 8 built-in facts, 49 `f.*` windowed/latest features), strict JSON type semantics, NFC+lower `contains_any`, and the 7-step bank decision pipeline (money-in, freeze, funds, rules, Dhaka hourly hold capacity, freeze action, balance & hold ledger, analyst verdicts).

## Running Locally

```bash
export GEMINI_API_KEY="your-key"
export PORT=8000
python3 main.py
```

If `GEMINI_API_KEY` is omitted, the engine automatically uses the built-in deterministic §1.7 compiler.

## Running Tests

### Unit & Integration Tests (`pytest`, standalone — no running server needed)

Run all unit & integration tests:
```bash
python3 -m pytest -v tests/
```

Run Night 0 replay tests (`Night_Watch_Night_0.json`):
```bash
python3 -m pytest -v tests/test_night_0.py
```

Run validation, out-of-order, concurrency, bank mechanics & Gemini mock tests:
```bash
python3 -m pytest -v tests/test_comprehensive.py
```

Run built-in facts, 49 features, `422 COMPILATION_FAILED`, tie-break & isolation tests:
```bash
python3 -m pytest -v tests/test_features_and_rules.py
```

### Live Server Tests (start `python3 main.py` first)

Run ALL live-server test suites at once against any URL/IP and save full results & failure details to `test2res.txt`:
```bash
python3 scripts/run_all_tests.py http://127.0.0.1:8000
```

Health check:
```bash
curl -i http://127.0.0.1:8000/health
```

Grader simulation (100-mark §11 rubric across 3 concurrent nights):
```bash
python3 scripts/test_2.py http://127.0.0.1:8000
```

Adversarial challenge suite (5-level nesting, 64-bit ints, 30-req rush, consecutive drops, isolation):
```bash
python3 scripts/test_1.py http://127.0.0.1:8000
```

Custom end-to-end adversarial test (card testing, freeze, analyst verdicts, capacity overflow):
```bash
python3 scripts/gemini_test_case.py http://127.0.0.1:8000
```

Deep integration stress replay (`gpt_data.json` with OOO wave, rules update, freeze & idempotency):
```bash
python3 scripts/gpt_test.py http://127.0.0.1:8000 scripts/gpt_data.json
```

Adversarial integrated case (`copilot_data.json`):
```bash
python3 scripts/copilot_test.py http://127.0.0.1:8000 scripts/copilot_data.json
```

## Deployment

- **Docker**: `docker build -t night-watch . && docker run -p 8000:8000 -e GEMINI_API_KEY=... night-watch`
- **Render / Railway / Fly.io**: Uses `Procfile` (`web: python3 main.py`) or `Dockerfile`; set `GEMINI_API_KEY` (and optional `GEMINI_MODEL`) in environment variables.
