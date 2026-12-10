"""Problem Statement §11 (pp. 14-15) 9-dimension marking system for all Night Watch test suites."""

from __future__ import annotations

import json
import threading
from typing import Any

DIMENSION_WEIGHTS: dict[str, int] = {
    "Facts & features": 18,
    "Rule engine": 14,
    "Concurrency": 12,
    "Out-of-order handling": 12,
    "Consequences (Taka)": 12,
    "Ledger": 10,
    "Idempotency": 9,
    "Validation": 7,
    "Isolation": 6,
}


class GraderScoreboard:
    def __init__(self, suite_name: str) -> None:
        self.suite_name = suite_name
        self._lock = threading.Lock()
        self.passed: dict[str, int] = {k: 0 for k in DIMENSION_WEIGHTS}
        self.total: dict[str, int] = {k: 0 for k in DIMENSION_WEIGHTS}
        self.failures: list[str] = []
        self.max_latency_s = 0.0
        self.taka_nights: list[tuple[float, float]] = []  # (saved_you, saved_ref)

    def record_latency(self, dt: float) -> None:
        with self._lock:
            if dt > self.max_latency_s:
                self.max_latency_s = dt

    def check(self, dimension: str, label: str, actual: Any, expected: Any) -> bool:
        ok = actual == expected
        if ok and isinstance(actual, (bool, int)) and isinstance(expected, (bool, int)):
            ok = type(actual) is type(expected)
        elif ok and isinstance(actual, (list, dict)):
            ok = json.dumps(actual, sort_keys=True) == json.dumps(expected, sort_keys=True)

        with self._lock:
            self.total[dimension] += 1
            if ok:
                self.passed[dimension] += 1
            else:
                self.failures.append(f"[{dimension}] {label}: got {actual!r}, expected {expected!r}")
        return ok

    def add_taka_night(
        self,
        fraud_held_or_declined: int,
        legit_held_or_declined: int,
        ref_saved: float,
    ) -> None:
        saved_you = fraud_held_or_declined - 1.5 * legit_held_or_declined
        with self._lock:
            self.taka_nights.append((saved_you, ref_saved))

    def print_report(self) -> int:
        print(f"\n=== {self.suite_name} — 9-DIMENSION SCORE (Problem Statement §11) ===")
        total_score = 0.0
        for dim, weight in DIMENSION_WEIGHTS.items():
            if dim == "Consequences (Taka)" and self.taka_nights:
                ratios = []
                for sy, sr in self.taka_nights:
                    if sr > 0:
                        ratios.append(max(0.0, min(1.0, sy / sr)))
                    else:
                        ratios.append(1.0 if sy >= sr else 0.0)
                marks = weight * (sum(ratios) / len(ratios))
                sy_tot = sum(sy for sy, _ in self.taka_nights)
                sr_tot = sum(sr for _, sr in self.taka_nights)
                detail = f"Taka saved {sy_tot:,.0f} / {sr_tot:,.0f}"
            else:
                t = self.total[dim]
                p = self.passed[dim]
                marks = (weight * p / t) if t > 0 else float(weight)
                detail = f"{p:3d}/{t:<3d} checks" if t > 0 else "  -/- (n/a) "
            total_score += marks
            print(f"  {dim:24s}: {detail:26s} -> {marks:5.2f} / {weight:2d}")

        print(f"  {'TOTAL':24s}: {'':26s} -> {total_score:6.2f} / 100.00")
        print(f"  Max /decide latency: {self.max_latency_s:.3f} s (limit 8.000 s)")

        if self.failures:
            print(f"\nFAILURES ({len(self.failures)}):")
            for err in self.failures:
                print("  -", err)
            return 1
        print("STATUS: PASS")
        return 0
