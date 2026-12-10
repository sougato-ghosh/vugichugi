import argparse
import asyncio
import json
import logging
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import aiohttp

T0 = datetime.fromisoformat("2026-12-10T22:10:00+06:00")


class C:
    OK = "\033[92m"
    WARN = "\033[93m"
    FAIL = "\033[91m"
    CYAN = "\033[96m"
    BOLD = "\033[1m"
    DIM = "\033[2m"
    END = "\033[0m"


DIMENSIONS = [
    ("Facts & features", 18),
    ("Rule engine", 14),
    ("Concurrency", 12),
    ("Out-of-order handling", 12),
    ("Consequences (Taka)", 12),
    ("Ledger", 10),
    ("Idempotency", 9),
    ("Validation", 7),
    ("Isolation", 6),
]


@dataclass
class DimensionStats:
    weight: int
    passed: int = 0
    total: int = 0
    failures: list[str] = field(default_factory=list)


class JudgeRecorder:
    def __init__(self, logger: logging.Logger):
        self.logger = logger
        self.dims = {name: DimensionStats(weight=w) for name, w in DIMENSIONS}
        self.latencies_ms: list[float] = []
        self.saved_you: float = 0.0
        self.saved_ref: float = 0.0

    def record_latency(self, ms: float):
        self.latencies_ms.append(ms)

    def check(self, dimension: str, name: str, condition: bool, detail: str = ""):
        d = self.dims[dimension]
        d.total += 1
        if condition:
            d.passed += 1
            self.logger.info(f"[PASS] [{dimension}] {name}")
        else:
            msg = f"[{dimension}] {name}" + (f" -> {detail}" if detail else "")
            d.failures.append(msg)
            self.logger.error(f"[FAIL] {msg}")

    def total_checks(self) -> tuple[int, int]:
        p = sum(d.passed for d in self.dims.values())
        t = sum(d.total for d in self.dims.values())
        return p, t

    def weighted_score(self) -> float:
        score = 0.0
        for d in self.dims.values():
            if d.total > 0:
                score += d.weight * (d.passed / d.total)
        return score

    def taka_ratio(self) -> float:
        if self.saved_ref <= 0:
            return 1.0 if self.saved_you >= 0 else 0.0
        return max(0.0, min(1.0, self.saved_you / self.saved_ref))


def normalize_endpoints(raw_url: str) -> tuple[str, str]:
    url = raw_url.strip().rstrip("/")
    if not url.startswith(("http://", "https://")):
        url = f"http://{url}"
    base = url[:-7] if url.endswith("/decide") else url
    return f"{base}/health", f"{base}/decide"


def ts(seconds_offset: int = 0) -> str:
    return (T0 + timedelta(seconds=seconds_offset)).isoformat(timespec="seconds")


def make_env(session_id: str, seq: int, ev_type: str, ts_offset: int) -> dict:
    return {
        "session_id": session_id,
        "seq": seq,
        "type": ev_type,
        "ts": ts(ts_offset),
        "received_at": ts(ts_offset + 1),
    }


C100 = {
    "id": "C-100",
    "segment": "SALARIED",
    "age_band": "26-35",
    "account_age_days": 1000,
    "last_active_days": 1,
    "avg_monthly_out": 30000,
    "home_geo": "Dhaka",
}
C200 = {
    "id": "C-200",
    "segment": "BUSINESS",
    "age_band": "36-45",
    "account_age_days": 500,
    "last_active_days": 2,
    "avg_monthly_out": 100000,
    "home_geo": "Rajshahi",
}
C300 = {
    "id": "C-300",
    "segment": "ELDERLY",
    "age_band": "60+",
    "account_age_days": 2400,
    "last_active_days": 400,
    "avg_monthly_out": 10000,
    "home_geo": "Khulna",
}
C_RUSH = {
    "id": "C-RUSH",
    "segment": "GENERAL",
    "age_band": "26-35",
    "account_age_days": 300,
    "last_active_days": 1,
    "avg_monthly_out": 20000,
    "home_geo": "Dhaka",
}

CP_FRAUD = {
    "account_id": "X-999",
    "bank": "Shadow Bank",
    "name": "Fraud Scammer Inc",
    "first_seen": "2026-01-01",
}
CP_SAFE = {
    "account_id": "X-111",
    "bank": "Safe Bank",
    "name": "Legit Corp",
    "first_seen": None,
}
CP_BEN = {
    "account_id": "X-555",
    "bank": "City Bank",
    "name": "Saved Payee Ltd",
    "first_seen": None,
}


async def post_json(
    session: aiohttp.ClientSession,
    decide_url: str,
    payload: dict,
    rec: JudgeRecorder,
    label: str,
    delay: float = 0.0,
):
    if delay > 0:
        await asyncio.sleep(delay)
    rec.logger.debug(f"--> REQ [{label}] {json.dumps(payload, ensure_ascii=False)}")
    t_start = time.perf_counter()
    try:
        async with session.post(decide_url, json=payload) as resp:
            raw_text = await resp.text()
            ms = (time.perf_counter() - t_start) * 1000.0
            rec.record_latency(ms)
            try:
                body = json.loads(raw_text)
            except Exception:
                body = {"_raw": raw_text}
            rec.logger.debug(f"<-- RES [{label}] HTTP {resp.status} ({ms:.1f}ms): {json.dumps(body, ensure_ascii=False)}")
            return resp.status, body, ms
    except Exception as exc:
        ms = (time.perf_counter() - t_start) * 1000.0
        rec.record_latency(ms)
        rec.logger.error(f"<-- ERR [{label}] ({ms:.1f}ms): {exc!r}")
        return 0, {"_exception": repr(exc)}, ms


async def post_raw(
    session: aiohttp.ClientSession,
    decide_url: str,
    raw_data: str,
    rec: JudgeRecorder,
    label: str,
):
    rec.logger.debug(f"--> RAW [{label}] {raw_data}")
    t_start = time.perf_counter()
    async with session.post(
        decide_url, data=raw_data, headers={"Content-Type": "application/json"}
    ) as resp:
        text = await resp.text()
        ms = (time.perf_counter() - t_start) * 1000.0
        rec.record_latency(ms)
        try:
            body = json.loads(text)
        except Exception:
            body = {"_raw": text}
        rec.logger.debug(f"<-- RES [{label}] HTTP {resp.status} ({ms:.1f}ms): {json.dumps(body, ensure_ascii=False)}")
        return resp.status, body, ms


def setup_logger(log_path: str) -> logging.Logger:
    logger = logging.getLogger("nightwatch_judge")
    logger.setLevel(logging.DEBUG)
    logger.handlers.clear()
    fh = logging.FileHandler(log_path, mode="w", encoding="utf-8")
    fh.setLevel(logging.DEBUG)
    fh.setFormatter(logging.Formatter("%(asctime)s | %(levelname)-5s | %(message)s"))
    logger.addHandler(fh)
    return logger


async def run_suite(raw_url: str, log_path: str):
    logger = setup_logger(log_path)
    rec = JudgeRecorder(logger)
    health_url, decide_url = normalize_endpoints(raw_url)
    sid_main = f"S-JUDGE-{uuid.uuid4().hex[:8]}"
    sid_iso = f"S-ISO-{uuid.uuid4().hex[:8]}"

    suite_start = time.perf_counter()
    timeout = aiohttp.ClientTimeout(total=15)

    async with aiohttp.ClientSession(timeout=timeout) as session:
        # 0. Health check
        t_h = time.perf_counter()
        async with session.get(health_url) as h_resp:
            h_ms = (time.perf_counter() - t_h) * 1000.0
            h_body = await h_resp.json()
            logger.info(f"GET {health_url} -> HTTP {h_resp.status} ({h_ms:.1f}ms) {h_body}")
            if h_resp.status != 200 or h_body.get("status") != "ok":
                print(f"{C.FAIL}Health check failed ({h_resp.status}): {h_body}{C.END}")
                return

        # 1. SESSION_START (Main & Isolation sessions)
        rules_v1 = {
            "version": "R-1",
            "default": {"decision": "APPROVE", "reason": "NONE"},
            "rules": [
                {
                    "id": "R-DISABLED",
                    "priority": 5,
                    "enabled": False,
                    "text": "If the number of earlier card payments of the same card in the 10 minutes before this one whose amount is 100 Taka or less is 1 or more, decline it as card testing, and don't check any further rules.",
                },
                {
                    "id": "R-HOLD",
                    "priority": 10,
                    "enabled": True,
                    "text": "If the amount is 20000 Taka or more, hold it for the analysts as an account takeover, and keep checking the rest.",
                },
                {
                    "id": "R-MULE",
                    "priority": 20,
                    "enabled": True,
                    "text": "If the number of outgoing payments (transfers, MFS cash-outs, card payments or bill payments) from the same account in the 10 minutes before this one is 2 or more, then decline it as mule activity, freeze the account, and don't check any further rules.",
                },
            ],
        }

        p1 = {
            **make_env(sid_main, 1, "SESSION_START", 0),
            "config": {
                "night_start": ts(0),
                "night_end": ts(14400),
                "hold_capacity_per_hour": 1,
                "gap_timeout_ms": 1800,
                "accounts": [
                    {"account_id": "A-100", "customer_id": "C-100", "balance": 50000},
                    {"account_id": "A-200", "customer_id": "C-200", "balance": 80000},
                    {"account_id": "A-300", "customer_id": "C-300", "balance": 20000},
                    {"account_id": "A-RUSH", "customer_id": "C-RUSH", "balance": 10000},
                ],
                "rules": rules_v1,
            },
        }
        s1, b1, _ = await post_json(session, decide_url, p1, rec, "Main Seq 1 SESSION_START")
        rec.check("Ledger", "SESSION_START returns 200 ACK", s1 == 200 and b1.get("decision") == "ACK", f"got {s1} {b1}")

        # Start parallel Isolation session sharing account_id A-100
        p_iso_1 = {
            **make_env(sid_iso, 1, "SESSION_START", 0),
            "config": {
                "night_start": ts(0),
                "night_end": ts(14400),
                "hold_capacity_per_hour": 5,
                "gap_timeout_ms": 1500,
                "accounts": [{"account_id": "A-100", "customer_id": "C-100", "balance": 50000}],
                "rules": {"version": "R-ISO", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": []},
            },
        }
        s_iso1, _, _ = await post_json(session, decide_url, p_iso_1, rec, "Iso Seq 1 SESSION_START")
        rec.check("Isolation", "Secondary session initializes cleanly", s_iso1 == 200, f"got {s_iso1}")

        # 2. VALIDATION SUITE (Must not consume seq 2!)
        s_bad_json, b_bad_json, _ = await post_raw(session, decide_url, "{not-valid-json", rec, "Val MALFORMED_JSON")
        rec.check("Validation", "400 MALFORMED_JSON", s_bad_json == 400 and b_bad_json.get("error") == "MALFORMED_JSON", f"got {s_bad_json} {b_bad_json}")

        p_unk_sess = {**make_env("S-DOES-NOT-EXIST-999", 1, "LOGIN", 1), "customer": C100, "device_id": "D-1", "geo": "Dhaka", "success": True}
        s_us, b_us, _ = await post_json(session, decide_url, p_unk_sess, rec, "Val UNKNOWN_SESSION")
        rec.check("Validation", "400 UNKNOWN_SESSION", s_us == 400 and b_us.get("error") == "UNKNOWN_SESSION", f"got {s_us} {b_us}")

        p_unk_type = make_env(sid_main, 2, "CRYPTO_BRIDGE", 2)
        s_ut, b_ut, _ = await post_json(session, decide_url, p_unk_type, rec, "Val UNKNOWN_TYPE")
        rec.check("Validation", "400 UNKNOWN_TYPE", s_ut == 400 and b_ut.get("error") == "UNKNOWN_TYPE", f"got {s_ut} {b_ut}")

        p_miss = {**make_env(sid_main, 2, "TRANSFER", 2), "customer": C100, "account_id": "A-100", "amount": 500, "device_id": "D-1", "geo": "Dhaka", "counterparty": CP_SAFE}
        s_mf, b_mf, _ = await post_json(session, decide_url, p_miss, rec, "Val MISSING_FIELD")
        rec.check("Validation", "400 MISSING_FIELD (absent rail)", s_mf == 400 and b_mf.get("error") == "MISSING_FIELD", f"got {s_mf} {b_mf}")

        p_null = {**p_miss, "rail": None}
        s_nf, b_nf, _ = await post_json(session, decide_url, p_null, rec, "Val NULL_FIELD")
        rec.check("Validation", "400 MISSING_FIELD (null rail)", s_nf == 400 and b_nf.get("error") == "MISSING_FIELD", f"got {s_nf} {b_nf}")

        p_inv = {**p_miss, "rail": "NPSB", "amount": -100}
        s_if, b_if, _ = await post_json(session, decide_url, p_inv, rec, "Val INVALID_FIELD")
        rec.check("Validation", "400 INVALID_FIELD (negative amount)", s_if == 400 and b_if.get("error") == "INVALID_FIELD", f"got {s_if} {b_if}")

        p_ua = {**p_miss, "rail": "NPSB", "account_id": "A-404"}
        s_ua, b_ua, _ = await post_json(session, decide_url, p_ua, rec, "Val UNKNOWN_ACCOUNT")
        rec.check("Validation", "400 UNKNOWN_ACCOUNT", s_ua == 400 and b_ua.get("error") == "UNKNOWN_ACCOUNT", f"got {s_ua} {b_ua}")

        p_ua_int = {**p_miss, "rail": "INTERNAL", "counterparty": {**CP_SAFE, "account_id": "A-404"}}
        s_uai, b_uai, _ = await post_json(session, decide_url, p_ua_int, rec, "Val UNKNOWN_ACCOUNT internal")
        rec.check("Validation", "400 UNKNOWN_ACCOUNT on INTERNAL payee", s_uai == 400 and b_uai.get("error") == "UNKNOWN_ACCOUNT", f"got {s_uai} {b_uai}")

        # 3. OUT-OF-ORDER BUFFERING, GAP TIMEOUT & FREEZE
        p4 = {**make_env(sid_main, 4, "TRANSFER", 4), "customer": C100, "account_id": "A-100", "amount": 5000, "rail": "NPSB", "device_id": "D-1", "geo": "Dhaka", "counterparty": CP_SAFE}
        p5 = {**make_env(sid_main, 5, "TRANSFER", 5), "customer": C100, "account_id": "A-100", "amount": 5000, "rail": "NPSB", "device_id": "D-1", "geo": "Dhaka", "counterparty": CP_SAFE}
        p6 = {**make_env(sid_main, 6, "TRANSFER", 6), "customer": C100, "account_id": "A-100", "amount": 5000, "rail": "NPSB", "device_id": "D-1", "geo": "Dhaka", "counterparty": CP_SAFE}

        t_ooo_start = time.perf_counter()
        t4 = asyncio.create_task(post_json(session, decide_url, p4, rec, "Seq 4 OOO"))
        t5 = asyncio.create_task(post_json(session, decide_url, p5, rec, "Seq 5 OOO"))
        t6 = asyncio.create_task(post_json(session, decide_url, p6, rec, "Seq 6 OOO"))

        await asyncio.sleep(0.15)
        p2 = {**make_env(sid_main, 2, "LOGIN", 2), "customer": C100, "device_id": "D-1", "geo": "Dhaka", "success": True}
        s2, b2, _ = await post_json(session, decide_url, p2, rec, "Seq 2 LOGIN (post-400)")
        rec.check("Validation", "400 errors do not consume seq 2 turn", s2 == 200 and b2.get("decision") == "ACK", f"got {s2} {b2}")

        (s4, b4, _), (s5, b5, _), (s6, b6, _) = await asyncio.gather(t4, t5, t6)
        ooo_elapsed_ms = (time.perf_counter() - t_ooo_start) * 1000.0

        rec.check("Out-of-order handling", "Buffered wave waits for gap_timeout_ms (~1800ms)", ooo_elapsed_ms >= 1650, f"resolved too fast in {ooo_elapsed_ms:.0f}ms")
        rec.check("Out-of-order handling", "Seq 4 resolves first (APPROVE, bal 45000)", s4 == 200 and b4.get("decision") == "APPROVE" and b4.get("balance_after") == 45000, f"got {b4}")
        rec.check("Out-of-order handling", "Seq 5 resolves second (APPROVE, bal 40000)", s5 == 200 and b5.get("decision") == "APPROVE" and b5.get("balance_after") == 40000, f"got {b5}")
        rec.check(
            "Out-of-order handling",
            "Seq 6 resolves third (DECLINE + FREEZE, bal 40000)",
            s6 == 200
            and b6.get("decision") == "DECLINE"
            and b6.get("reason_codes") == ["MULE_ACTIVITY"]
            and b6.get("actions") == [{"type": "FREEZE", "account_id": "A-100"}]
            and b6.get("balance_after") == 40000,
            f"got {b6}",
        )
        # Disabled rule fact leakage check
        facts4 = b4.get("facts") or {}
        rec.check(
            "Facts & features",
            "Echoes enabled feature f.out_count_10m=0 and omits disabled f.small_card_10m",
            facts4.get("f.out_count_10m") == 0 and "f.small_card_10m" not in facts4,
            f"facts={facts4}",
        )

        # Late Seq 3 -> 409 STALE_SEQ
        p3 = {**make_env(sid_main, 3, "LOGIN", 3), "customer": C100, "device_id": "D-1", "geo": "Dhaka", "success": True}
        s3, b3, _ = await post_json(session, decide_url, p3, rec, "Seq 3 STALE_SEQ")
        rec.check("Out-of-order handling", "Dropped seq 3 rejected with 409 STALE_SEQ", s3 == 409 and b3.get("error") == "STALE_SEQ", f"got {s3} {b3}")

        # 4. FREEZE ENFORCEMENT & MONEY IN BYPASS
        p7 = {**make_env(sid_main, 7, "TRANSFER", 10), "customer": C100, "account_id": "A-100", "amount": 1000, "rail": "NPSB", "device_id": "D-1", "geo": "Dhaka", "counterparty": CP_SAFE}
        s7, b7, _ = await post_json(session, decide_url, p7, rec, "Seq 7 Frozen Debit")
        rec.check("Ledger", "Frozen account declines money-out with ACCOUNT_FROZEN", s7 == 200 and b7.get("decision") == "DECLINE" and b7.get("reason_codes") == ["ACCOUNT_FROZEN"] and b7.get("balance_after") == 40000, f"got {b7}")

        p8 = {**make_env(sid_main, 8, "SALARY_CREDIT", 11), "customer": C100, "account_id": "A-100", "amount": 20000, "source": "Byte Corp"}
        s8, b8, _ = await post_json(session, decide_url, p8, rec, "Seq 8 Salary Credit")
        rec.check("Ledger", "SALARY_CREDIT bypasses freeze and credits balance (60000)", s8 == 200 and b8.get("decision") == "APPROVE" and b8.get("balance_after") == 60000, f"got {b8}")

        # Isolation check on A-100 in sid_iso
        p_iso_2 = {**make_env(sid_iso, 2, "TRANSFER", 12), "customer": C100, "account_id": "A-100", "amount": 1000, "rail": "NPSB", "device_id": "D-1", "geo": "Dhaka", "counterparty": CP_SAFE}
        s_iso2, b_iso2, _ = await post_json(session, decide_url, p_iso_2, rec, "Iso Seq 2 A-100 Transfer")
        rec.check("Isolation", "A-100 freeze in main session does not leak to parallel session", s_iso2 == 200 and b_iso2.get("decision") == "APPROVE" and b_iso2.get("balance_after") == 49000, f"got {b_iso2}")

        # 5. HOLD CAPACITY, STEP 3 INSUFFICIENT FUNDS & IDEMPOTENCY
        # Seq 9: Hold 25000 on A-200 (hour 22 capacity 1 -> 0). This is fraud (later FRAUD verdict).
        p9 = {**make_env(sid_main, 9, "TRANSFER", 20), "customer": C200, "account_id": "A-200", "amount": 25000, "rail": "NPSB", "device_id": "D-2", "geo": "Rajshahi", "counterparty": CP_FRAUD}
        s9, b9, _ = await post_json(session, decide_url, p9, rec, "Seq 9 HOLD (cap 1->0)")
        rec.check("Ledger", "Seq 9 reserves 25000 on HOLD (bal 55000)", s9 == 200 and b9.get("decision") == "HOLD" and b9.get("balance_after") == 55000, f"got {b9}")
        rec.saved_ref += 25000.0
        if s9 == 200 and b9.get("decision") in ("HOLD", "DECLINE"):
            rec.saved_you += 25000.0

        # Seq 10: Matches R-HOLD, but hour 22 capacity exhausted -> Step 5 APPROVE with HOLD_CAPACITY_EXCEEDED
        p10 = {**make_env(sid_main, 10, "TRANSFER", 25), "customer": C200, "account_id": "A-200", "amount": 20000, "rail": "NPSB", "device_id": "D-2", "geo": "Rajshahi", "counterparty": CP_SAFE}
        s10, b10, _ = await post_json(session, decide_url, p10, rec, "Seq 10 Cap Exceeded")
        rec.check(
            "Ledger",
            "Capacity exhausted converts HOLD to APPROVE with HOLD_CAPACITY_EXCEEDED",
            s10 == 200
            and b10.get("decision") == "APPROVE"
            and b10.get("reason_codes") == ["HOLD_CAPACITY_EXCEEDED"]
            and b10.get("matched_rules") == ["R-HOLD"]
            and b10.get("balance_after") == 35000,
            f"got {b10}",
        )

        # Seq 11: Amount 40000 > available balance 35000 -> Step 3 INSUFFICIENT_FUNDS
        p11 = {**make_env(sid_main, 11, "TRANSFER", 30), "customer": C200, "account_id": "A-200", "amount": 40000, "rail": "NPSB", "device_id": "D-2", "geo": "Rajshahi", "counterparty": CP_SAFE}
        s11, b11, _ = await post_json(session, decide_url, p11, rec, "Seq 11 Insufficient Funds")
        rec.check(
            "Ledger",
            "Step 3 short-circuits with INSUFFICIENT_FUNDS and empty matched_rules",
            s11 == 200
            and b11.get("decision") == "DECLINE"
            and b11.get("reason_codes") == ["INSUFFICIENT_FUNDS"]
            and b11.get("matched_rules") == []
            and b11.get("balance_after") == 35000,
            f"got {b11}",
        )

        # Idempotency & Payload Mismatch on Seq 9
        s9_dup, b9_dup, _ = await post_json(session, decide_url, p9, rec, "Seq 9 Duplicate")
        rec.check("Idempotency", "Duplicate seq 9 returns exact original response", s9_dup == 200 and b9_dup == b9, f"orig={b9} dup={b9_dup}")

        p9_mod = {**p9, "amount": 25001}
        s9_mis, b9_mis, _ = await post_json(session, decide_url, p9_mod, rec, "Seq 9 Mismatch")
        rec.check("Idempotency", "Modified payload on seq 9 returns 409 PAYLOAD_MISMATCH", s9_mis == 409 and b9_mis.get("error") == "PAYLOAD_MISMATCH", f"got {s9_mis} {b9_mis}")

        # 6. ANALYST VERDICTS (FRAUD release + INTERNAL transfer LEGIT capture)
        p12 = {**make_env(sid_main, 12, "ANALYST_VERDICT", 40), "ref_seq": 9, "verdict": "FRAUD"}
        s12, b12, _ = await post_json(session, decide_url, p12, rec, "Seq 12 Verdict FRAUD on 9")
        rec.check("Ledger", "ANALYST_VERDICT FRAUD returns 200 ACK", s12 == 200 and b12.get("decision") == "ACK", f"got {b12}")

        # Repeat verdict on already-resolved seq 9 -> no-op
        p13 = {**make_env(sid_main, 13, "ANALYST_VERDICT", 45), "ref_seq": 9, "verdict": "LEGIT"}
        s13, b13, _ = await post_json(session, decide_url, p13, rec, "Seq 13 Repeat Verdict")
        rec.check("Ledger", "Repeated verdict on resolved hold returns 200 ACK", s13 == 200 and b13.get("decision") == "ACK", f"got {b13}")

        # Cross Dhaka hour boundary: +3300s from 22:10:00 -> 23:05:00 (fresh hold capacity = 1!)
        p14 = {
            **make_env(sid_main, 14, "TRANSFER", 3300),
            "customer": C200,
            "account_id": "A-200",
            "amount": 20000,
            "rail": "INTERNAL",
            "device_id": "D-2",
            "geo": "Rajshahi",
            "counterparty": {"account_id": "A-300", "bank": "Byte City Bank", "name": "Elderly User", "first_seen": None},
        }
        s14, b14, _ = await post_json(session, decide_url, p14, rec, "Seq 14 Hour-23 INTERNAL HOLD")
        rec.check(
            "Ledger",
            "Hour 23 resets hold capacity; A-200 released+debited (60000 - 20000 = 40000)",
            s14 == 200 and b14.get("decision") == "HOLD" and b14.get("balance_after") == 40000,
            f"got {b14}",
        )

        # Resolve Seq 14 as LEGIT -> captures hold and credits A-300 (20000 -> 40000)
        p15 = {**make_env(sid_main, 15, "ANALYST_VERDICT", 3310), "ref_seq": 14, "verdict": "LEGIT"}
        s15, b15, _ = await post_json(session, decide_url, p15, rec, "Seq 15 Verdict LEGIT on 14")
        rec.check("Ledger", "ANALYST_VERDICT LEGIT on INTERNAL transfer returns 200 ACK", s15 == 200 and b15.get("decision") == "ACK", f"got {b15}")

        # 7. MID-NIGHT RULES_UPDATE, PRIORITY TIE-BREAK, STRICT TYPES, MISSING FACTS & UNDEFINED KEYWORD
        p16 = {**make_env(sid_main, 16, "BENEFICIARY_ADD", 3320), "customer": C300, "beneficiary": CP_BEN}
        s16, _, _ = await post_json(session, decide_url, p16, rec, "Seq 16 BENEFICIARY_ADD")
        rec.check("Facts & features", "BENEFICIARY_ADD recorded for C-300", s16 == 200, f"got {s16}")

        rules_v2 = {
            "version": "R-2",
            "default": {"decision": "APPROVE", "reason": "NONE"},
            "rules": [
                {
                    "id": "R-TYPE",
                    "priority": 5,
                    "enabled": True,
                    "text": "If whether this is a transfer to a payee this customer has never paid before is equal to the number 1, decline it as card testing, and don't check any further rules.",
                },
                {
                    "id": "R-TIE-B",
                    "priority": 10,
                    "enabled": True,
                    "text": 'If both the sum of outgoing payments (transfers, MFS cash-outs, card payments or bill payments) from the same account in the 30 minutes before this one, including this one, is at least 20000 Taka and it is not the case that the merchant\'s category is equal to "GROCERY", then decline it as account takeover, and don\'t check any further rules.',
                },
                {
                    "id": "R-TIE-A",
                    "priority": 10,
                    "enabled": True,
                    "text": 'If both whether the bank\'s analysts have confirmed this payee as a fraudster is equal to true and the payee\'s name contains any of these, ignoring case: "scammer", "fraud", then hold it for the analysts as a social engineering scam, and keep checking the rest.',
                },
                {
                    "id": "R-UNDEF",
                    "priority": 15,
                    "enabled": True,
                    "text": "If the customer's external bureau risk score is more than 80, decline it as dormant reactivation, and don't check any further rules.",
                },
                {
                    "id": "R-BEN",
                    "priority": 20,
                    "enabled": True,
                    "text": "If all of these: the full minutes since this customer last added this payee as a beneficiary is 5 minutes or less, whether the location is the customer's home city or district is equal to false, and the percentage of the customer's average monthly outgoing amount is at least 50, then hold it for the analysts as dormant reactivation, and keep checking the rest.",
                },
            ],
        }
        p17 = {**make_env(sid_main, 17, "RULES_UPDATE", 3350), "rules": rules_v2}
        s17, b17, _ = await post_json(session, decide_url, p17, rec, "Seq 17 RULES_UPDATE R-2")
        rec.check(
            "Rule engine",
            "RULES_UPDATE (including undefined keyword rule) compiles to 200 ACK",
            s17 == 200 and b17.get("decision") == "ACK",
            f"got {s17} {b17}",
        )

        # Seq 18: Transfer on A-200 to CP_FRAUD -> tests tie-break R-TIE-A before R-TIE-B, f.out_sum_30m_inc=25000, not(missing)
        p18 = {**make_env(sid_main, 18, "TRANSFER", 3380), "customer": C200, "account_id": "A-200", "amount": 5000, "rail": "NPSB", "device_id": "D-2", "geo": "Dhaka", "counterparty": CP_FRAUD}
        s18, b18, _ = await post_json(session, decide_url, p18, rec, "Seq 18 Tie-Break & Confirmed Fraud")
        rec.saved_ref += 5000.0
        if s18 == 200 and b18.get("decision") in ("HOLD", "DECLINE"):
            rec.saved_you += 5000.0

        rec.check(
            "Rule engine",
            "Equal-priority ties break by ASCII id (R-TIE-A before R-TIE-B) and stop=true halts",
            s18 == 200
            and b18.get("decision") == "DECLINE"
            and b18.get("matched_rules") == ["R-TIE-A", "R-TIE-B"]
            and b18.get("reason_codes") == ["SOCIAL_ENGINEERING_SCAM", "ACCOUNT_TAKEOVER"],
            f"got {b18}",
        )
        facts18 = b18.get("facts") or {}
        rec.check(
            "Facts & features",
            "Computes f.out_sum_30m_inc=25000, confirmed_fraud=true, geo_is_home=false, pct_avg=5",
            facts18.get("f.out_sum_30m_inc") == 25000
            and facts18.get("counterparty.confirmed_fraud") is True
            and facts18.get("txn.geo_is_home") is False
            and facts18.get("txn.amount_pct_of_monthly_avg") == 5
            and facts18.get("counterparty.mins_since_beneficiary_add") is None,
            f"facts={facts18}",
        )

        # Seq 19: Transfer on A-300 (received 20000 from Seq 15 -> balance 40000!) to CP_BEN
        # Tests: (a) A-300 received INTERNAL credit, (b) strict bool!=1 on R-TYPE, (c) mins_since_beneficiary_add=2, (d) undefined keyword=false
        p19 = {**make_env(sid_main, 19, "TRANSFER", 3440), "customer": C300, "account_id": "A-300", "amount": 5000, "rail": "NPSB", "device_id": "D-3", "geo": "Dhaka", "counterparty": CP_BEN}
        s19, b19, _ = await post_json(session, decide_url, p19, rec, "Seq 19 A-300 Strict Type & Ben Add")
        rec.saved_ref += 5000.0
        if s19 == 200 and b19.get("decision") in ("HOLD", "DECLINE"):
            rec.saved_you += 5000.0

        rec.check(
            "Rule engine",
            "Strict type check (bool != 1) & undefined keyword (missing -> false) bypass R-TYPE and R-UNDEF",
            s19 == 200
            and b19.get("decision") == "HOLD"
            and b19.get("matched_rules") == ["R-BEN"]
            and b19.get("reason_codes") == ["DORMANT_REACTIVATION"],
            f"got {b19}",
        )
        facts19 = b19.get("facts") or {}
        rec.check(
            "Facts & features",
            "Computes counterparty.is_new=true, mins_since_beneficiary_add=2, pct_avg=50",
            facts19.get("counterparty.is_new") is True
            and facts19.get("counterparty.mins_since_beneficiary_add") == 2
            and facts19.get("txn.amount_pct_of_monthly_avg") == 50,
            f"facts={facts19}",
        )
        rec.check(
            "Ledger",
            "A-300 balance reflects Seq 15 INTERNAL credit (40000) minus Seq 19 HOLD (5000) = 35000",
            b19.get("balance_after") == 35000,
            f"got balance_after={b19.get('balance_after')}",
        )

        # 8. CONCURRENCY RUSH HOUR BURST ON A-RUSH (Balance 10000, 15 x 1000 Taka parallel)
        rush_tasks = []
        for idx in range(15):
            seq_num = 20 + idx
            p_rush = {
                **make_env(sid_main, seq_num, "TRANSFER", 3500 + idx),
                "customer": C_RUSH,
                "account_id": "A-RUSH",
                "amount": 1000,
                "rail": "NPSB",
                "device_id": "D-RUSH",
                "geo": "Dhaka",
                "counterparty": CP_SAFE,
            }
            rush_tasks.append(asyncio.create_task(post_json(session, decide_url, p_rush, rec, f"Rush Seq {seq_num}")))

        rush_results = await asyncio.gather(*rush_tasks)
        rush_approves = sum(1 for st, bd, _ in rush_results if st == 200 and bd.get("decision") == "APPROVE")
        rush_insuff = sum(1 for st, bd, _ in rush_results if st == 200 and bd.get("reason_codes") == ["INSUFFICIENT_FUNDS"])
        rush_min_bal = min((bd.get("balance_after", 0) for st, bd, _ in rush_results if st == 200), default=-1)

        rec.check(
            "Concurrency",
            "15 parallel 1000-Taka debits on 10000 balance -> 10 APPROVE, 5 INSUFFICIENT_FUNDS, min balance >= 0",
            rush_approves == 10 and rush_insuff == 5 and rush_min_bal == 0,
            f"approves={rush_approves}, insuff={rush_insuff}, min_bal={rush_min_bal}",
        )

        # 9. SESSION END & TAKA SCORE
        s_end, b_end, _ = await post_json(session, decide_url, make_env(sid_main, 35, "SESSION_END", 3600), rec, "Seq 35 SESSION_END")
        await post_json(session, decide_url, make_env(sid_iso, 3, "SESSION_END", 3600), rec, "Iso Seq 3 SESSION_END")
        rec.check("Ledger", "SESSION_END returns 200 ACK", s_end == 200 and b_end.get("decision") == "ACK", f"got {b_end}")

        rec.check(
            "Consequences (Taka)",
            f"Taka saved matches reference ({rec.saved_you:.0f} / {rec.saved_ref:.0f})",
            rec.taka_ratio() == 1.0,
            f"saved_you={rec.saved_you}, saved_ref={rec.saved_ref}",
        )

    total_wall_s = time.perf_counter() - suite_start
    print_quality_report(decide_url, sid_main, log_path, rec, total_wall_s)


def print_quality_report(decide_url: str, session_id: str, log_path: str, rec: JudgeRecorder, wall_s: float):
    passed, total = rec.total_checks()
    score = rec.weighted_score()
    lats = sorted(rec.latencies_ms)
    avg_ms = sum(lats) / len(lats) if lats else 0.0
    p95_ms = lats[int(0.95 * (len(lats) - 1))] if lats else 0.0
    max_ms = lats[-1] if lats else 0.0
    timeouts = sum(1 for x in lats if x > 8000.0)

    print(f"\n{C.BOLD}{C.CYAN}=== NIGHT WATCH QUALITY REPORT ==={C.END}")
    print(f"Target   : {decide_url}")
    print(f"Session  : {session_id}")
    print(f"Log File : {log_path}\n")

    print(f"{'Dimension':<24} {'Weight':>6} {'Checks':>9} {'Score':>8}  {'Status'}")
    print("-" * 62)
    for name, weight in DIMENSIONS:
        d = rec.dims[name]
        dim_score = weight * (d.passed / d.total) if d.total else 0.0
        ok = d.passed == d.total
        tag = f"{C.OK}PASS{C.END}" if ok else f"{C.FAIL}FAIL{C.END}"
        print(f"{name:<24} {weight:>6} {f'{d.passed}/{d.total}':>9} {dim_score:>7.2f}  {tag}")
    print("-" * 62)

    verdict_color = C.OK if passed == total and timeouts == 0 else C.FAIL
    verdict_text = "PASSED" if passed == total and timeouts == 0 else "FAILED"

    print(f"{C.BOLD}{'TOTAL':<24} {'100':>6} {f'{passed}/{total}':>9} {score:>7.2f}  {verdict_color}{verdict_text}{C.END}\n")
    print(f"Taka Saved : {rec.saved_you:,.0f} / {rec.saved_ref:,.0f} BDT (Score: {rec.taka_ratio():.2f})")
    print(f"Timing     : Wall {wall_s:.2f}s | Avg {avg_ms:.0f}ms | P95 {p95_ms:.0f}ms | Max {max_ms:.0f}ms | >8s Timeouts: {timeouts}")

    all_failures = [f for d in rec.dims.values() for f in d.failures]
    if all_failures:
        print(f"\n{C.FAIL}{C.BOLD}Failed Checks ({len(all_failures)}):{C.END}")
        for f in all_failures:
            print(f"  - {f}")
        print(f"{C.DIM}See {log_path} for full request/response traces.{C.END}")
    print()


if __name__ == "__main__":
    default_log = f"nightwatch_{datetime.now().strftime('%Y%m%d_%H%M%S')}.log"
    parser = argparse.ArgumentParser(description="Night Watch Edge-Case Quality Judge")
    parser.add_argument(
        "url",
        nargs="?",
        default="http://127.0.0.1:8000",
        help="Base URL or IP:port of the Night Watch API (default: http://127.0.0.1:8000)",
    )
    parser.add_argument(
        "--log",
        default=default_log,
        help=f"Path to detailed debug log file (default: {default_log})",
    )
    args = parser.parse_args()
    asyncio.run(run_suite(args.url, args.log))