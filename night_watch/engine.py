"""Rule evaluator, feature computer, validation, and decision pipeline."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional

from .keywords import (
    ALL_GRADED_FACTS,
    BUILTIN_FACTS,
    EVENT_FIELDS,
    EVENT_TYPES,
    FEATURES,
    MONEY_IN_TYPES,
    MONEY_OUT_TYPES,
    MONEY_TYPES,
    VALID_AGE_BANDS,
    VALID_ENTRY_MODES,
    VALID_RAILS,
    VALID_SEGMENTS,
    VALID_VERDICTS,
)

DHAKA_TZ = timezone(timedelta(hours=6))
TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:Z|[+-]\d{2}:\d{2})$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

DECISION_SEVERITY = {"APPROVE": 0, "HOLD": 1, "DECLINE": 2}


def json_type(val: Any) -> str:
    if val is None:
        return "null"
    if isinstance(val, bool):
        return "bool"
    if isinstance(val, int):
        return "int"
    if isinstance(val, float):
        return "float"
    if isinstance(val, str):
        return "str"
    if isinstance(val, list):
        return "list"
    if isinstance(val, dict):
        return "dict"
    return "other"


def is_strict_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def json_equal(a: Any, b: Any) -> bool:
    ta, tb = json_type(a), json_type(b)
    if ta != tb:
        return False
    if ta == "list":
        return len(a) == len(b) and all(json_equal(x, y) for x, y in zip(a, b))
    if ta == "dict":
        return a.keys() == b.keys() and all(json_equal(a[k], b[k]) for k in a)
    return a == b


def parse_dhaka_ts(ts_str: Any) -> tuple[int, datetime]:
    if not isinstance(ts_str, str) or not TS_RE.match(ts_str):
        raise ValueError("Invalid timestamp format")
    dt = datetime.fromisoformat(ts_str)
    if dt.tzinfo is None:
        raise ValueError("Missing timezone")
    dt_dhaka = dt.astimezone(DHAKA_TZ)
    return int(dt.timestamp()), dt_dhaka


def parse_ymd_date(date_str: Any) -> date:
    if not isinstance(date_str, str) or not DATE_RE.match(date_str):
        raise ValueError("Invalid date format")
    return date.fromisoformat(date_str)


def get_dotted(obj: Any, path: str) -> Any:
    cur = obj
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
        if cur is None:
            return None
    return cur


@dataclass
class HistoryRecord:
    seq: int
    epoch: int
    dt: datetime
    event: dict[str, Any]


@dataclass
class AccountState:
    account_id: str
    customer_id: str
    available_balance: int
    frozen: bool = False


@dataclass
class HoldRecord:
    seq: int
    account_id: str
    amount: int
    event_type: str
    counterparty_account_id: Optional[str]
    rail: Optional[str]


class ValidationError(Exception):
    def __init__(self, status: int, code: str) -> None:
        super().__init__(code)
        self.status = status
        self.code = code


def _require_non_null(obj: dict[str, Any], key: str) -> Any:
    if key not in obj or obj[key] is None:
        raise ValidationError(400, "MISSING_FIELD")
    return obj[key]


def _require_str(obj: dict[str, Any], key: str, non_empty: bool = False) -> str:
    val = _require_non_null(obj, key)
    if not isinstance(val, str):
        raise ValidationError(400, "INVALID_FIELD")
    if non_empty and len(val) == 0:
        raise ValidationError(400, "INVALID_FIELD")
    return val


def _require_int(obj: dict[str, Any], key: str, min_val: Optional[int] = None) -> int:
    val = _require_non_null(obj, key)
    if not is_strict_int(val):
        raise ValidationError(400, "INVALID_FIELD")
    if min_val is not None and val < min_val:
        raise ValidationError(400, "INVALID_FIELD")
    return val


def _validate_customer(cust: Any) -> None:
    if not isinstance(cust, dict):
        raise ValidationError(400, "INVALID_FIELD")
    _require_str(cust, "id", non_empty=True)
    seg = _require_str(cust, "segment")
    if seg not in VALID_SEGMENTS:
        raise ValidationError(400, "INVALID_FIELD")
    age_band = _require_str(cust, "age_band")
    if age_band not in VALID_AGE_BANDS:
        raise ValidationError(400, "INVALID_FIELD")
    _require_int(cust, "account_age_days", min_val=0)
    _require_int(cust, "last_active_days", min_val=0)
    _require_int(cust, "avg_monthly_out", min_val=0)
    _require_str(cust, "home_geo", non_empty=True)


def validate_event_structure(event: Any) -> tuple[int, datetime]:
    """Validate envelope + type-specific fields. Returns (ts_epoch, ts_dhaka)."""
    if not isinstance(event, dict):
        raise ValidationError(400, "MALFORMED_JSON")

    # Required envelope fields
    session_id = _require_str(event, "session_id", non_empty=True)
    _ = session_id
    _require_int(event, "seq", min_val=1)
    ev_type = _require_str(event, "type")
    if ev_type not in EVENT_TYPES:
        raise ValidationError(400, "UNKNOWN_TYPE")

    ts_raw = _require_non_null(event, "ts")
    received_raw = _require_non_null(event, "received_at")
    try:
        ts_epoch, ts_dt = parse_dhaka_ts(ts_raw)
        rec_epoch, _ = parse_dhaka_ts(received_raw)
    except ValueError:
        raise ValidationError(400, "INVALID_FIELD")
    if rec_epoch < ts_epoch:
        raise ValidationError(400, "INVALID_FIELD")

    if ev_type == "SESSION_START":
        cfg = _require_non_null(event, "config")
        if not isinstance(cfg, dict):
            raise ValidationError(400, "INVALID_FIELD")
        ns = _require_non_null(cfg, "night_start")
        ne = _require_non_null(cfg, "night_end")
        try:
            parse_dhaka_ts(ns)
            parse_dhaka_ts(ne)
        except ValueError:
            raise ValidationError(400, "INVALID_FIELD")
        _require_int(cfg, "hold_capacity_per_hour", min_val=0)
        _require_int(cfg, "gap_timeout_ms", min_val=0)
        accounts = _require_non_null(cfg, "accounts")
        if not isinstance(accounts, list):
            raise ValidationError(400, "INVALID_FIELD")
        for acc in accounts:
            if not isinstance(acc, dict):
                raise ValidationError(400, "INVALID_FIELD")
            _require_str(acc, "account_id", non_empty=True)
            _require_str(acc, "customer_id", non_empty=True)
            _require_int(acc, "balance", min_val=0)
        rules = _require_non_null(cfg, "rules")
        if not isinstance(rules, dict):
            raise ValidationError(400, "INVALID_FIELD")
        return ts_epoch, ts_dt

    if ev_type == "SESSION_END":
        return ts_epoch, ts_dt

    if ev_type == "RULES_UPDATE":
        rules = _require_non_null(event, "rules")
        if not isinstance(rules, dict):
            raise ValidationError(400, "INVALID_FIELD")
        return ts_epoch, ts_dt

    if ev_type == "ANALYST_VERDICT":
        _require_int(event, "ref_seq", min_val=1)
        verdict = _require_str(event, "verdict")
        if verdict not in VALID_VERDICTS:
            raise ValidationError(400, "INVALID_FIELD")
        return ts_epoch, ts_dt

    # All remaining events require customer
    cust = _require_non_null(event, "customer")
    _validate_customer(cust)

    if ev_type == "SIM_SWAP":
        return ts_epoch, ts_dt

    if ev_type == "DEVICE_CHANGE":
        _require_str(event, "old_device_id", non_empty=True)
        _require_str(event, "new_device_id", non_empty=True)
        return ts_epoch, ts_dt

    if ev_type == "LOGIN":
        _require_str(event, "device_id", non_empty=True)
        _require_str(event, "geo", non_empty=True)
        succ = _require_non_null(event, "success")
        if not isinstance(succ, bool):
            raise ValidationError(400, "INVALID_FIELD")
        return ts_epoch, ts_dt

    if ev_type == "PASSWORD_RESET":
        _require_str(event, "device_id", non_empty=True)
        _require_str(event, "method", non_empty=True)
        return ts_epoch, ts_dt

    if ev_type == "BENEFICIARY_ADD":
        ben = _require_non_null(event, "beneficiary")
        if not isinstance(ben, dict):
            raise ValidationError(400, "INVALID_FIELD")
        _require_str(ben, "account_id", non_empty=True)
        _require_str(ben, "bank", non_empty=True)
        _require_str(ben, "name", non_empty=True)
        return ts_epoch, ts_dt

    # Money events
    _require_str(event, "account_id", non_empty=True)
    _require_int(event, "amount", min_val=1)

    if ev_type == "SALARY_CREDIT":
        _require_str(event, "source", non_empty=True)
    elif ev_type == "REMITTANCE_IN":
        _require_str(event, "source_country", non_empty=True)
    elif ev_type == "BILL_PAY":
        _require_str(event, "biller_category", non_empty=True)
    elif ev_type == "CARD_TXN":
        _require_str(event, "card_id", non_empty=True)
        entry_mode = _require_str(event, "entry_mode")
        if entry_mode not in VALID_ENTRY_MODES:
            raise ValidationError(400, "INVALID_FIELD")
        merch = _require_non_null(event, "merchant")
        if not isinstance(merch, dict):
            raise ValidationError(400, "INVALID_FIELD")
        _require_str(merch, "id", non_empty=True)
        _require_str(merch, "category", non_empty=True)
        _require_str(merch, "country", non_empty=True)
    elif ev_type == "MFS_CASHOUT":
        _require_str(event, "agent_id", non_empty=True)
        _require_str(event, "geo", non_empty=True)
        if "memo" in event and event["memo"] is not None and not isinstance(event["memo"], str):
            raise ValidationError(400, "INVALID_FIELD")
    elif ev_type == "TRANSFER":
        rail = _require_str(event, "rail")
        if rail not in VALID_RAILS:
            raise ValidationError(400, "INVALID_FIELD")
        _require_str(event, "device_id", non_empty=True)
        _require_str(event, "geo", non_empty=True)
        cp = _require_non_null(event, "counterparty")
        if not isinstance(cp, dict):
            raise ValidationError(400, "INVALID_FIELD")
        _require_str(cp, "account_id", non_empty=True)
        _require_str(cp, "bank", non_empty=True)
        _require_str(cp, "name", non_empty=True)
        if "first_seen" not in cp:
            raise ValidationError(400, "MISSING_FIELD")
        if cp["first_seen"] is not None:
            try:
                parse_ymd_date(cp["first_seen"])
            except ValueError:
                raise ValidationError(400, "INVALID_FIELD")
        if "memo" in event and event["memo"] is not None and not isinstance(event["memo"], str):
            raise ValidationError(400, "INVALID_FIELD")

    return ts_epoch, ts_dt


def extract_fact_names(cond: dict[str, Any], out: set[str]) -> None:
    if "fact" in cond:
        out.add(cond["fact"])
    elif "all" in cond:
        for c in cond["all"]:
            extract_fact_names(c, out)
    elif "any" in cond:
        for c in cond["any"]:
            extract_fact_names(c, out)
    elif "not" in cond:
        extract_fact_names(cond["not"], out)


def compute_builtin_fact(
    fact_name: str,
    event: dict[str, Any],
    event_epoch: int,
    event_dt: datetime,
    accounts: dict[str, AccountState],
    confirmed_fraud_payees: set[str],
    history: list[HistoryRecord],
) -> Any:
    ev_type = event["type"]
    if fact_name == "account.balance":
        if ev_type not in MONEY_OUT_TYPES:
            return None
        return accounts[event["account_id"]].available_balance

    if fact_name == "txn.hour":
        if ev_type not in MONEY_OUT_TYPES:
            return None
        return event_dt.hour

    if fact_name == "txn.geo_is_home":
        if ev_type not in MONEY_OUT_TYPES:
            return None
        geo = event.get("geo")
        if geo is None:
            return None
        return geo == event["customer"]["home_geo"]

    if fact_name == "txn.amount_pct_of_monthly_avg":
        if ev_type not in MONEY_OUT_TYPES:
            return None
        avg_out = event["customer"]["avg_monthly_out"]
        return (event["amount"] * 100) // max(1, avg_out)

    if fact_name == "counterparty.is_new":
        if ev_type != "TRANSFER":
            return None
        return event["counterparty"]["first_seen"] is None

    if fact_name == "counterparty.first_seen_days":
        if ev_type != "TRANSFER":
            return None
        fs = event["counterparty"]["first_seen"]
        if fs is None:
            return None
        return (event_dt.date() - parse_ymd_date(fs)).days

    if fact_name == "counterparty.confirmed_fraud":
        if ev_type != "TRANSFER":
            return None
        return event["counterparty"]["account_id"] in confirmed_fraud_payees

    if fact_name == "counterparty.mins_since_beneficiary_add":
        if ev_type != "TRANSFER":
            return None
        cust_id = event["customer"]["id"]
        cp_acc = event["counterparty"]["account_id"]
        for rec in reversed(history):
            re_ev = rec.event
            if re_ev["type"] == "BENEFICIARY_ADD":
                rcust = get_dotted(re_ev, "customer.id")
                rben = get_dotted(re_ev, "beneficiary.account_id")
                if (
                    rcust is not None
                    and rben is not None
                    and json_equal(rcust, cust_id)
                    and json_equal(rben, cp_acc)
                ):
                    return (event_epoch - rec.epoch) // 60
        return None

    return None


def _matches_feature_filter(ev: dict[str, Any], filter_kind: Optional[str]) -> bool:
    if filter_kind is None:
        return True
    if filter_kind == "success_false":
        return ev.get("success") is False
    if filter_kind == "success_true":
        return ev.get("success") is True
    if filter_kind == "amount_gte_10000":
        amt = ev.get("amount")
        return is_strict_int(amt) and amt >= 10000
    if filter_kind == "amount_lte_100":
        amt = ev.get("amount")
        return is_strict_int(amt) and amt <= 100
    if filter_kind == "new_cp":
        return ev.get("type") == "TRANSFER" and get_dotted(ev, "counterparty.first_seen") is None
    return False


def compute_feature(
    feat_name: str,
    event: dict[str, Any],
    event_epoch: int,
    history: list[HistoryRecord],
) -> Any:
    spec = FEATURES.get(feat_name)
    if spec is None:
        return None

    curr_key = get_dotted(event, spec.key_path)
    if curr_key is None:
        return None
    curr_key_tag = (json_type(curr_key), curr_key)

    if spec.agg in ("latest_field", "mins_since"):
        for rec in reversed(history):
            re_ev = rec.event
            if re_ev["type"] not in spec.event_types:
                continue
            rk = get_dotted(re_ev, spec.key_path)
            if rk is None or (json_type(rk), rk) != curr_key_tag:
                continue
            if not _matches_feature_filter(re_ev, spec.filter_kind):
                continue
            if spec.agg == "mins_since":
                return (event_epoch - rec.epoch) // 60
            return get_dotted(re_ev, spec.value_path)  # type: ignore[arg-type]
        return None

    min_epoch = event_epoch - spec.window_mins * 60  # type: ignore[operator]
    qualifying: list[dict[str, Any]] = []

    for rec in reversed(history):
        if rec.epoch < min_epoch:
            break
        re_ev = rec.event
        if re_ev["type"] not in spec.event_types:
            continue
        rk = get_dotted(re_ev, spec.key_path)
        if rk is None or (json_type(rk), rk) != curr_key_tag:
            continue
        if not _matches_feature_filter(re_ev, spec.filter_kind):
            continue
        qualifying.append(re_ev)

    if spec.include_current:
        if (
            event["type"] in spec.event_types
            and _matches_feature_filter(event, spec.filter_kind)
        ):
            qualifying.append(event)

    if spec.agg == "count":
        return len(qualifying)

    if spec.agg == "sum":
        total = 0
        for ev in qualifying:
            val = get_dotted(ev, spec.value_path)  # type: ignore[arg-type]
            if is_strict_int(val):
                total += val
        return total

    if spec.agg == "max":
        best: Optional[int] = None
        for ev in qualifying:
            val = get_dotted(ev, spec.value_path)  # type: ignore[arg-type]
            if is_strict_int(val):
                if best is None or val > best:
                    best = val
        return best

    if spec.agg == "nunique":
        seen: set[tuple[str, Any]] = set()
        for ev in qualifying:
            val = get_dotted(ev, spec.value_path)  # type: ignore[arg-type]
            if val is not None:
                vt = json_type(val)
                if vt in ("str", "int", "bool", "float"):
                    seen.add((vt, val))
        return len(seen)

    return None


def compute_fact_value(
    fact_name: str,
    event: dict[str, Any],
    event_epoch: int,
    event_dt: datetime,
    accounts: dict[str, AccountState],
    confirmed_fraud_payees: set[str],
    history: list[HistoryRecord],
) -> Any:
    if fact_name in EVENT_FIELDS:
        return get_dotted(event, fact_name[len("event."):])
    if fact_name in BUILTIN_FACTS:
        return compute_builtin_fact(
            fact_name, event, event_epoch, event_dt, accounts, confirmed_fraud_payees, history
        )
    if fact_name in FEATURES:
        return compute_feature(fact_name, event, event_epoch, history)
    return None


def _nfc_lower(s: str) -> str:
    return unicodedata.normalize("NFC", s).lower()


def eval_condition(cond: dict[str, Any], fact_values: dict[str, Any]) -> bool:
    if "all" in cond:
        return all(eval_condition(c, fact_values) for c in cond["all"])
    if "any" in cond:
        return any(eval_condition(c, fact_values) for c in cond["any"])
    if "not" in cond:
        return not eval_condition(cond["not"], fact_values)

    fact_name = cond["fact"]
    op = cond["op"]
    target = cond["value"] if "value" in cond else None
    val = fact_values.get(fact_name, None)

    if op == "is_missing":
        return val is None

    if val is None:
        return False

    vt = json_type(val)

    if op in ("eq", "neq"):
        tt = json_type(target)
        if vt != tt:
            return False
        eq = val == target
        return eq if op == "eq" else not eq

    if op in ("gt", "gte", "lt", "lte"):
        if vt != "int" or json_type(target) != "int":
            return False
        if op == "gt":
            return val > target
        if op == "gte":
            return val >= target
        if op == "lt":
            return val < target
        return val <= target

    if op in ("in", "not_in"):
        if not isinstance(target, list):
            return False
        found = any(vt == json_type(elem) and val == elem for elem in target)
        return found if op == "in" else not found

    if op == "contains_any":
        if vt != "str" or not isinstance(target, list):
            return False
        norm_val = _nfc_lower(val)
        for elem in target:
            if isinstance(elem, str) and _nfc_lower(elem) in norm_val:
                return True
        return False

    return False
