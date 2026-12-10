#!/usr/bin/env python3
"""Run all live-server test suites against a target URL/IP and write full results to test2res.txt."""

from __future__ import annotations

import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT / "scripts"
DEFAULT_OUT = ROOT / "test2res.txt"


def normalize_url(raw: str) -> str:
    u = raw.strip().rstrip("/")
    if not u.startswith(("http://", "https://")):
        u = "http://" + u
    return u


def check_health(base_url: str) -> tuple[bool, str]:
    t0 = time.monotonic()
    req = urllib.request.Request(f"{base_url}/health", method="GET")
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            body = r.read().decode("utf-8", errors="replace")
            dt = time.monotonic() - t0
            ok = r.status == 200 and '"ok"' in body
            return ok, f"GET /health -> HTTP {r.status} {body} ({dt:.3f}s)"
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")
        return False, f"GET /health -> HTTP {e.code} {body}"
    except Exception as exc:
        return False, f"GET /health -> ERROR: {exc!r}"


def main() -> int:
    if len(sys.argv) < 2:
        print(f"Usage: {sys.argv[0]} <ip-or-base-url> [output-file]")
        print(f"Example: {sys.argv[0]} http://127.0.0.1:8000")
        return 2

    base_url = normalize_url(sys.argv[1])
    out_path = Path(sys.argv[2]) if len(sys.argv) >= 3 else DEFAULT_OUT

    suites: list[tuple[str, list[str]]] = [
        ("test_1.py", [sys.executable, str(SCRIPTS_DIR / "test_1.py"), base_url]),
        ("test_2.py", [sys.executable, str(SCRIPTS_DIR / "test_2.py"), base_url]),
        ("gemini_test_case.py", [sys.executable, str(SCRIPTS_DIR / "gemini_test_case.py"), base_url]),
        ("gpt_test.py", [sys.executable, str(SCRIPTS_DIR / "gpt_test.py"), base_url, str(SCRIPTS_DIR / "gpt_data.json")]),
        ("copilot_test.py", [sys.executable, str(SCRIPTS_DIR / "copilot_test.py"), base_url, str(SCRIPTS_DIR / "copilot_data.json")]),
    ]

    lines: list[str] = []
    lines.append(f"Night Watch Full Test Run")
    lines.append(f"Target : {base_url}")
    lines.append(f"Time   : {time.strftime('%Y-%m-%d %H:%M:%S %z')}")
    lines.append("")

    health_ok, health_msg = check_health(base_url)
    lines.append(health_msg)
    print(health_msg)
    if not health_ok:
        lines.append("\nABORTED: /health check failed.")
        out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        print(f"Results written to {out_path}")
        return 1

    any_failed = False
    summary_rows: list[str] = []
    total_passed_checks = 0
    total_all_checks = 0
    overall_max_lat = 0.0

    for name, cmd in suites:
        print(f"\nRunning {name} ...", flush=True)
        t0 = time.monotonic()
        proc = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace")
        elapsed = time.monotonic() - t0
        combined = (proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")

        # Parse checks & total score & max latency from scoreboard output
        checks_passed = 0
        checks_total = 0
        for m in re.finditer(r":\s+(\d+)/(\d+)\s+checks", combined):
            checks_passed += int(m.group(1))
            checks_total += int(m.group(2))
        total_passed_checks += checks_passed
        total_all_checks += checks_total

        m_score = re.search(r"TOTAL\s+:\s+->\s+([0-9.]+)\s*/\s*100\.00", combined)
        score_str = f"{m_score.group(1)}/100.00" if m_score else "n/a"

        m_lat = re.search(r"Max /decide latency:\s+([0-9.]+)\s*s", combined)
        lat_val = float(m_lat.group(1)) if m_lat else 0.0
        if lat_val > overall_max_lat:
            overall_max_lat = lat_val

        status_str = "PASS" if proc.returncode == 0 else "FAIL"
        if proc.returncode != 0:
            any_failed = True

        row = f"  {name:22s}: {status_str:4s} | {checks_passed:3d}/{checks_total:<3d} checks | score {score_str:13s} | max_lat {lat_val:.3f}s | elapsed {elapsed:.2f}s"
        summary_rows.append(row)
        print(row)

        lines.append("=" * 78)
        lines.append(f"SUITE: {name}  ({status_str}, {checks_passed}/{checks_total} checks, score {score_str}, elapsed {elapsed:.2f}s)")
        lines.append("=" * 78)
        lines.append(combined.strip())
        lines.append("")

    summary_block = [
        "",
        "=" * 78,
        "OVERALL SUMMARY",
        "=" * 78,
        *summary_rows,
        f"  TOTAL CHECKS PASSED: {total_passed_checks}/{total_all_checks}",
        f"  OVERALL MAX LATENCY: {overall_max_lat:.3f} s (limit 8.000 s)",
        f"  OVERALL STATUS     : {'FAIL' if any_failed else 'PASS'}",
        "=" * 78,
    ]

    full_text = "\n".join([*lines, *summary_block]) + "\n"
    out_path.write_text(full_text, encoding="utf-8")

    print("\n".join(summary_block))
    print(f"\nDetailed results saved in UTF-8 to: {out_path}")
    return 1 if any_failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
