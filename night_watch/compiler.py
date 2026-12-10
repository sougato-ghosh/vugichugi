"""Rule compiler: Gemini-first with structured validation, caching, and deterministic §1.7 fallback."""

from __future__ import annotations

import json
import os
import re
import threading
import urllib.error
import urllib.request
from typing import Any, Optional

from .keywords import (
    ALL_KNOWN_KEYWORDS,
    BUILTIN_FACTS,
    EVENT_FIELDS,
    FEATURES,
    VALID_DECISIONS,
    VALID_OPERATORS,
    VALID_REASONS,
)

GEMINI_MODEL_DEFAULT = "gemini-2.5-flash"

SYSTEM_PROMPT = """You are the Night Watch Rule Compiler for Byte City Bank.
Your job is to translate natural-English fraud rules into exact JSON ASTs matching the Night Watch Rule Language.

Return a JSON object: {"rules": [ { "id": ..., "when": ..., "then": ..., "stop": ... }, ... ]}.

COMPILED RULE SCHEMA:
{
  "id": string,
  "when": condition,
  "then": {
    "decision": "APPROVE" | "HOLD" | "DECLINE",
    "reason": "ACCOUNT_TAKEOVER" | "MULE_ACTIVITY" | "SOCIAL_ENGINEERING_SCAM" | "CARD_TESTING" | "DORMANT_REACTIVATION" | "NONE",
    "freeze": boolean
  },
  "stop": boolean
}

CONDITION FORMS:
- {"fact": string, "op": operator, "value": any}
  operators: "eq", "neq", "gt", "gte", "lt", "lte", "in", "not_in", "contains_any", "is_missing"
  (for "is_missing", omit "value" or set "value": null)
- {"all": [condition, ...]}
- {"any": [condition, ...]}
- {"not": condition}

RULES & CONVENTIONS:
1. "freeze" is true ONLY when "freeze the account" is stated on a DECLINE rule; otherwise false.
2. "stop" is true for "don't check any further rules", false for "keep checking the rest".
3. Types are STRICT:
   - booleans are true / false
   - numbers are integers (e.g. 50000, 60, -5)
   - if text explicitly specifies a mismatched type like "the number 1" for a boolean fact or "the string \\"7000\\"" for a numeric fact, preserve that exact JSON type (1 or "7000").
   - enum values in plain words map to their exact uppercase enum:
     * Event types: LOGIN, DEVICE_CHANGE, SIM_SWAP, PASSWORD_RESET, BENEFICIARY_ADD, TRANSFER, MFS_CASHOUT, CARD_TXN, BILL_PAY, SALARY_CREDIT, REMITTANCE_IN, ANALYST_VERDICT
     * Rails: NPSB, BEFTN, RTGS, INTERNAL
     * Segments: STUDENT, SALARIED, BUSINESS, ELDERLY, EXPAT_FAMILY, GENERAL
     * Age bands: "18-25", "26-35", "36-45", "46-59", "60+"
     * Entry modes: ONLINE, POS
     * Verdicts: FRAUD, LEGIT
4. Boundaries:
   - "X or more", "at least X" -> "gte"
   - "X or less", "no more than X" -> "lte"
   - "more than X" -> "gt"
   - "less than X" -> "lt"
5. Not & missing:
   - "is not equal to", "is something other than" -> "neq"
   - "it is not the case that ..." -> {"not": ...}
   - "is missing or null" -> "is_missing"
6. Lists:
   - "is one of ..." -> "in"
   - "is none of ..." -> "not_in"
   - "contains any of these, ignoring case: ..." -> "contains_any"
   - empty list -> []
7. If a rule mentions a fact or feature NOT in the Keyword Table below (e.g., a risk score, or a window not in the table like 7 minutes or 40 minutes), NEVER map it to a different window/keyword! Emit a non-table name like "unknown.risk_score" or "unknown.out_count_7m".

COMPLETE KEYWORD TABLE:
Event fields:
- event.type (LOGIN, DEVICE_CHANGE, SIM_SWAP, PASSWORD_RESET, BENEFICIARY_ADD, TRANSFER, MFS_CASHOUT, CARD_TXN, BILL_PAY, SALARY_CREDIT, REMITTANCE_IN, ANALYST_VERDICT)
- event.amount (whole Taka, money events)
- event.account_id
- event.customer.id
- event.customer.segment (STUDENT, SALARIED, BUSINESS, ELDERLY, EXPAT_FAMILY, GENERAL)
- event.customer.age_band (18-25, 26-35, 36-45, 46-59, 60+)
- event.customer.account_age_days (days since account opened)
- event.customer.last_active_days (days since customer's last activity before tonight)
- event.customer.avg_monthly_out (average monthly outgoing amount in Taka)
- event.customer.home_geo (usual city or district)
- event.geo (city/district where event was made)
- event.device_id
- event.rail (NPSB, BEFTN, RTGS, INTERNAL)
- event.memo
- event.counterparty.account_id
- event.counterparty.bank
- event.counterparty.name
- event.counterparty.first_seen
- event.agent_id
- event.card_id
- event.merchant.id
- event.merchant.category
- event.merchant.country
- event.entry_mode (ONLINE, POS)
- event.biller_category
- event.source
- event.source_country
- event.success (whether login worked)
- event.old_device_id
- event.new_device_id
- event.method (how password was reset)
- event.beneficiary.account_id
- event.beneficiary.bank
- event.beneficiary.name
- event.ref_seq
- event.verdict (FRAUD, LEGIT)

Built-in facts:
- account.balance: available balance of account_id just before this event
- txn.hour: hour in Dhaka (0-23) when event happened
- txn.geo_is_home: whether geo equals customer.home_geo
- txn.amount_pct_of_monthly_avg: floor(amount * 100 / max(1, avg_monthly_out))
- counterparty.is_new: whether this is a transfer to a payee never paid before (first_seen is null)
- counterparty.first_seen_days: days ago in Dhaka customer first paid this payee
- counterparty.confirmed_fraud: whether analysts confirmed this payee as a fraudster
- counterparty.mins_since_beneficiary_add: full minutes since customer last added this payee as a beneficiary

Features:
- f.agents_90m: distinct event.agent_id among MFS cash-outs of same account in 90m (current counts)
- f.bills_20m: earlier bill payments of same account in 20m (current does not count)
- f.card_30m: earlier card payments of same card in 30m
- f.card_cnt_5m: earlier card payments of same card in 5m
- f.card_count_10m: earlier card payments of same card in 10m
- f.card_max_120m: largest amount among card payments of same card in 120m (current counts)
- f.card_max_30m: largest amount among earlier card payments of same card in 30m
- f.card_txn_15m: earlier card payments of same card in 15m
- f.cash_count_60m: earlier MFS cash-outs of same customer in 60m
- f.cash_max_45m: largest amount among earlier MFS cash-outs of same account in 45m
- f.cashouts_10m: earlier MFS cash-outs of same account in 10m
- f.cp_senders_30m: distinct account_id among transfers of same payee account in 30m (current counts)
- f.cust_amt_60m: sum of amount over earlier transfers or logins of same customer in 60m
- f.dev_big_60m: earlier transfers or MFS cash-outs of same device with amount >= 10000 in 60m
- f.dev_fail_30m: earlier failed logins of same device in 30m
- f.dev_people_60m: distinct customer.id among earlier logins or transfers of same device in 60m
- f.devices_60m: distinct device_id among earlier logins of same customer in 60m
- f.failed_25m: earlier failed logins of same customer in 25m
- f.failed_logins_20m, f.failed_logins_30m, f.failed_logins_45m, f.failed_logins_60m: earlier failed logins of same customer in 20/30/45/60m
- f.last_memo: memo of latest earlier transfer of same account
- f.last_out_memo: memo of latest earlier transfer or MFS cash-out of same account
- f.last_reset_method: method of latest earlier password reset of same customer
- f.mins_since_device_change: full minutes since latest earlier device change of same customer
- f.mins_since_fail: full minutes since latest earlier failed login of same customer
- f.mins_since_login: full minutes since latest earlier successful login of same customer
- f.mins_since_out: full minutes since latest earlier outgoing payment (transfer, MFS cash-out, card payment, bill payment) of same account
- f.mins_since_reset: full minutes since latest earlier password reset of same customer
- f.mins_since_sim_swap: full minutes since latest earlier SIM swap of same customer
- f.new_device: new_device_id of latest earlier device change of same customer
- f.out_cnt_60m: earlier outgoing payments (transfers, MFS cash-outs, card payments, bill payments) of same account in 60m
- f.out_count_10m, f.out_count_15m, f.out_count_20m, f.out_count_25m, f.out_count_30m: earlier outgoing payments (transfers, MFS cash-outs, card payments, bill payments) of same account in 10/15/20/25/30m
- f.out_new_sum_90m: sum of amount over earlier transfers to new payees (first_seen null) of same account in 90m
- f.out_sum_30m_inc: sum of amount over outgoing payments of same account in 30m (current counts)
- f.out_sum_15m, f.out_sum_30m, f.out_sum_60m, f.out_sum_90m: sum of amount over earlier outgoing payments of same account in 15/30/60/90m
- f.payers_60m: distinct account_id among earlier transfers of same payee account in 60m (current does NOT count)
- f.senders_15m: distinct account_id among transfers of same payee account in 15m (current counts)
- f.senders_to_cp_60m: distinct account_id among transfers of same payee account in 60m (current counts)
- f.small_card_10m: earlier card payments of same card with amount <= 100 in 10m
- f.tr_max_60m: largest amount among earlier transfers of same account in 60m

FEW-SHOT EXAMPLES:
Input: [{"id": "R-1", "text": "If the customer's SIM was swapped 60 minutes ago or less, and it's a transfer to a payee they have never paid before, and on top of both of those either the amount is 50000 Taka or more or the account has already sent 1 or more outgoing payments (transfers, MFS cash-outs, card payments or bill payments) in the 10 minutes before this one, then decline it as an account takeover, freeze the account, and don't check any further rules."}]
Output: {"rules": [{"id": "R-1", "when": {"all": [{"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60}, {"fact": "counterparty.is_new", "op": "eq", "value": true}, {"any": [{"fact": "event.amount", "op": "gte", "value": 50000}, {"fact": "f.out_count_10m", "op": "gte", "value": 1}]}]}, "then": {"decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "freeze": true}, "stop": true}]}

Input: [{"id": "R-2", "text": "If it is not the case that the memo is missing or null, and the memo contains any of these, ignoring case: \\"gift\\", \\"bonus\\", hold it for the analysts as a social engineering scam, and keep checking the rest."}]
Output: {"rules": [{"id": "R-2", "when": {"all": [{"not": {"fact": "event.memo", "op": "is_missing"}}, {"fact": "event.memo", "op": "contains_any", "value": ["gift", "bonus"]}]}, "then": {"decision": "HOLD", "reason": "SOCIAL_ENGINEERING_SCAM", "freeze": false}, "stop": false}]}
"""


def validate_compiled_rule(compiled: Any, expected_id: str) -> Optional[dict[str, Any]]:
    if not isinstance(compiled, dict):
        return None
    if compiled.get("id") != expected_id:
        return None
    then = compiled.get("then")
    if not isinstance(then, dict):
        return None
    dec = then.get("decision")
    reason = then.get("reason")
    if dec not in VALID_DECISIONS or reason not in VALID_REASONS:
        return None
    freeze = bool(then.get("freeze", False)) if dec == "DECLINE" else False
    stop = compiled.get("stop")
    if not isinstance(stop, bool):
        return None
    when = compiled.get("when")
    if not _validate_condition(when, depth=0):
        return None
    return {
        "id": expected_id,
        "when": when,
        "then": {"decision": dec, "reason": reason, "freeze": freeze},
        "stop": stop,
    }


def _validate_condition(cond: Any, depth: int) -> bool:
    if depth > 12 or not isinstance(cond, dict):
        return False
    if "all" in cond and len(cond) == 1:
        ch = cond["all"]
        return isinstance(ch, list) and all(_validate_condition(c, depth + 1) for c in ch)
    if "any" in cond and len(cond) == 1:
        ch = cond["any"]
        return isinstance(ch, list) and all(_validate_condition(c, depth + 1) for c in ch)
    if "not" in cond and len(cond) == 1:
        return _validate_condition(cond["not"], depth + 1)
    if "fact" in cond and "op" in cond:
        if not isinstance(cond["fact"], str) or cond["op"] not in VALID_OPERATORS:
            return False
        if cond["op"] != "is_missing" and "value" not in cond:
            return False
        return True
    return False


# ---------------------------------------------------------------------------
# Deterministic §1.7 fallback compiler
# ---------------------------------------------------------------------------

_REASON_PHRASES = [
    ("account takeover", "ACCOUNT_TAKEOVER"),
    ("mule activity", "MULE_ACTIVITY"),
    ("social engineering scam", "SOCIAL_ENGINEERING_SCAM"),
    ("card testing", "CARD_TESTING"),
    ("dormant reactivation", "DORMANT_REACTIVATION"),
    ("no fraud reason", "NONE"),
]

_EVENT_TYPE_PHRASES = [
    ("analyst verdict", "ANALYST_VERDICT"),
    ("incoming remittance", "REMITTANCE_IN"),
    ("beneficiary add", "BENEFICIARY_ADD"),
    ("password reset", "PASSWORD_RESET"),
    ("device change", "DEVICE_CHANGE"),
    ("salary credit", "SALARY_CREDIT"),
    ("card payment", "CARD_TXN"),
    ("bill payment", "BILL_PAY"),
    ("mfs cash-out", "MFS_CASHOUT"),
    ("mfs cashout", "MFS_CASHOUT"),
    ("sim swap", "SIM_SWAP"),
    ("transfer", "TRANSFER"),
    ("login", "LOGIN"),
]

_ENUM_PHRASES = {
    "npsb": "NPSB",
    "beftn": "BEFTN",
    "rtgs": "RTGS",
    "internal": "INTERNAL",
    "online": "ONLINE",
    "pos": "POS",
    "fraud": "FRAUD",
    "legit": "LEGIT",
    "student": "STUDENT",
    "salaried": "SALARIED",
    "business": "BUSINESS",
    "elderly": "ELDERLY",
    "expat_family": "EXPAT_FAMILY",
    "expat family": "EXPAT_FAMILY",
    "general": "GENERAL",
    "18-25": "18-25",
    "26-35": "26-35",
    "36-45": "36-45",
    "46-59": "46-59",
    "60+": "60+",
}


def _extract_outcome_and_cond(text: str) -> tuple[dict[str, Any], bool, str]:
    t = text.strip()

    # Stop flag
    stop = False
    if re.search(r"don['’]t check any further rules|do not check any further rules", t, re.I):
        stop = True
    elif re.search(r"keep checking the rest", t, re.I):
        stop = False
    else:
        raise ValueError("Missing stop flag")

    # Decision
    dec_match = re.search(r"\b(approve|hold|decline)\s+it\b", t, re.I)
    if not dec_match:
        dec_match = re.search(r"\b(approve|hold|decline)\s+(?:the\s+)?(?:transaction|payment|event)\b", t, re.I)
    if not dec_match:
        raise ValueError("Missing decision")
    decision = dec_match.group(1).upper()

    # Reason
    reason = None
    lower_t = t.lower()
    for phrase, code in _REASON_PHRASES:
        if phrase in lower_t:
            reason = code
            break
    if reason is None:
        raise ValueError("Missing reason")

    freeze = (decision == "DECLINE") and bool(re.search(r"freeze the account", t, re.I))

    # Extract condition text
    # Form 1: "If <cond>, then <outcome>." or "If <cond>, <outcome>."
    # Form 2: "<outcome> when <cond>. Once that matches, <stop>."
    cond_str = ""
    # Remove trailing stop sentence if present
    cleaned = re.sub(r"[.;,]?\s*(?:once that matches,?\s*)?(?:and\s+)?(?:don['’]t check any further rules|do not check any further rules|keep checking the rest)\.?\s*$", "", t, flags=re.I).strip()

    if re.match(r"^(?:if|when)\s+", cleaned, re.I):
        # Split at ", then <decision>" or ", <decision> it" or ", <hold/decline/approve>"
        m = re.search(r",?\s*(?:then\s+)?\b(?:approve|hold|decline)\s+it\b", cleaned, re.I)
        if not m:
            raise ValueError("Could not split condition from outcome")
        cond_str = cleaned[:m.start()].strip()
        cond_str = re.sub(r"^(?:if|when)\s+", "", cond_str, flags=re.I).strip().rstrip(",")
    else:
        # Outcome first: "... when <cond>" or "... if <cond>"
        m = re.search(r"\b(?:when|if)\s+", cleaned, re.I)
        if not m:
            raise ValueError("Could not locate condition")
        cond_str = cleaned[m.end():].strip().rstrip(".")

    then = {"decision": decision, "reason": reason, "freeze": freeze}
    return then, stop, cond_str


def _mask_quotes(s: str) -> tuple[str, list[str]]:
    quotes: list[str] = []

    def _repl(m: re.Match[str]) -> str:
        quotes.append(m.group(1))
        return f"__Q{len(quotes) - 1}__"

    masked = re.sub(r'"([^"]*)"', _repl, s)
    return masked, quotes


def _unmask_str(s: str, quotes: list[str]) -> str:
    return re.sub(r"__Q(\d+)__", lambda m: f'"{quotes[int(m.group(1))]}"', s)


def _split_top_level(s: str, sep_pattern: str) -> list[str]:
    """Split s on sep_pattern ignoring parenthesized regions."""
    parts: list[str] = []
    depth = 0
    i = 0
    last = 0
    while i < len(s):
        ch = s[i]
        if ch == "(":
            depth += 1
        elif ch == ")" and depth > 0:
            depth -= 1
        elif depth == 0:
            m = re.match(sep_pattern, s[i:], re.I)
            if m:
                parts.append(s[last:i].strip())
                i += m.end()
                last = i
                continue
        i += 1
    parts.append(s[last:].strip())
    return [p for p in parts if p]


def _parse_value_token(tok: str, quotes: list[str]) -> Any:
    t = tok.strip().rstrip(".")
    # Explicit typed overrides: "the number 1", "the string __Q0__"
    m_num = re.match(r"^(?:the\s+)?number\s+(-?\d+)$", t, re.I)
    if m_num:
        return int(m_num.group(1))
    m_str = re.match(r"^(?:the\s+)?string\s+__Q(\d+)__$", t, re.I)
    if m_str:
        return quotes[int(m_str.group(1))]
    m_q = re.match(r"^__Q(\d+)__$", t)
    if m_q:
        return quotes[int(m_q.group(1))]
    if re.fullmatch(r"-?\d+", t):
        return int(t)
    tl = t.lower()
    if tl == "true":
        return True
    if tl == "false":
        return False
    if tl == "null":
        return None
    if tl in _ENUM_PHRASES:
        return _ENUM_PHRASES[tl]
    for phrase, ev_type in _EVENT_TYPE_PHRASES:
        if phrase in tl:
            return ev_type
    # Age band phrasing like "aged 60 or more"
    if "60 or more" in tl or "60+" in tl:
        return "60+"
    for ab in ("18-25", "26-35", "36-45", "46-59"):
        if ab in tl:
            return ab
    return _unmask_str(t, quotes).strip('"')


def _parse_value_list(s: str, quotes: list[str]) -> list[Any]:
    tl = s.lower()
    if "empty list" in tl:
        return []
    # Split on ", " and " or " / " and "
    raw_items = re.split(r"\s*,\s*|\s+(?:or|and)\s+", s.strip())
    return [_parse_value_token(item, quotes) for item in raw_items if item.strip()]


def _identify_fact(clause_lower: str) -> str:
    # Check specific feature patterns first (most specific to least)
    # 1. Mins since
    if ("sim swap" in clause_lower or ("sim" in clause_lower and "swap" in clause_lower)) and (
        "minute" in clause_lower or "ago" in clause_lower or "since" in clause_lower
    ):
        return "f.mins_since_sim_swap"
    if "device change" in clause_lower and ("minute" in clause_lower or "ago" in clause_lower or "since" in clause_lower):
        return "f.mins_since_device_change"
    if "password reset" in clause_lower and ("minute" in clause_lower or "ago" in clause_lower or "since" in clause_lower):
        return "f.mins_since_reset"
    if ("beneficiary" in clause_lower or "saved" in clause_lower) and ("minute" in clause_lower or "ago" in clause_lower or "since" in clause_lower):
        return "counterparty.mins_since_beneficiary_add"
    if "failed" in clause_lower and "login" in clause_lower and ("ago" in clause_lower or "since" in clause_lower) and "in the" not in clause_lower:
        return "f.mins_since_fail"
    if ("successful login" in clause_lower or ("login" in clause_lower and "succeeded" in clause_lower)) and ("ago" in clause_lower or "since" in clause_lower):
        return "f.mins_since_login"
    if "outgoing payment" in clause_lower and ("ago" in clause_lower or "since" in clause_lower) and "in the" not in clause_lower:
        return "f.mins_since_out"

    # 2. Outgoing payments sums & counts
    if "outgoing payment" in clause_lower:
        if "sum" in clause_lower or "total" in clause_lower:
            if "including this" in clause_lower or "also counts" in clause_lower:
                if "30" in clause_lower:
                    return "f.out_sum_30m_inc"
            for n in (15, 30, 60, 90):
                if f"{n} minute" in clause_lower:
                    return f"f.out_sum_{n}m"
            return "unknown.out_sum"
        if "60 minute" in clause_lower:
            return "f.out_cnt_60m"
        for n in (10, 15, 20, 25, 30):
            if f"{n} minute" in clause_lower:
                return f"f.out_count_{n}m"
        return "unknown.out_count"

    # 3. Failed logins
    if ("failed to log in" in clause_lower or "failed login" in clause_lower):
        if "same device" in clause_lower or "this device" in clause_lower:
            if "30 minute" in clause_lower:
                return "f.dev_fail_30m"
            return "unknown.dev_fail"
        if "25 minute" in clause_lower:
            return "f.failed_25m"
        for n in (20, 30, 45, 60):
            if f"{n} minute" in clause_lower:
                return f"f.failed_logins_{n}m"
        return "unknown.failed_logins"

    # 4. Card features
    if "card payment" in clause_lower:
        if "largest" in clause_lower or "max" in clause_lower:
            if "120 minute" in clause_lower:
                return "f.card_max_120m"
            if "30 minute" in clause_lower:
                return "f.card_max_30m"
            return "unknown.card_max"
        if "100" in clause_lower and "10 minute" in clause_lower:
            return "f.small_card_10m"
        if "5 minute" in clause_lower:
            return "f.card_cnt_5m"
        if "10 minute" in clause_lower:
            return "f.card_count_10m"
        if "15 minute" in clause_lower:
            return "f.card_txn_15m"
        if "30 minute" in clause_lower:
            return "f.card_30m"

    # 5. MFS cash-outs & agents
    if "agent" in clause_lower and ("different" in clause_lower or "distinct" in clause_lower) and "90 minute" in clause_lower:
        return "f.agents_90m"
    if "mfs cash-out" in clause_lower or "mfs cashout" in clause_lower:
        if ("largest" in clause_lower or "max" in clause_lower) and "45 minute" in clause_lower:
            return "f.cash_max_45m"
        if "60 minute" in clause_lower and "customer" in clause_lower:
            return "f.cash_count_60m"
        if "10 minute" in clause_lower:
            return "f.cashouts_10m"

    # 6. Bills
    if "bill payment" in clause_lower and "20 minute" in clause_lower:
        return "f.bills_20m"

    # 7. Payee / senders features
    if ("payee" in clause_lower or "same payee" in clause_lower) and ("different" in clause_lower or "distinct" in clause_lower or "senders" in clause_lower or "accounts" in clause_lower):
        if "15 minute" in clause_lower:
            return "f.senders_15m"
        if "30 minute" in clause_lower:
            return "f.cp_senders_30m"
        if "60 minute" in clause_lower:
            if "does not count" in clause_lower or "earlier" in clause_lower and "also counts" not in clause_lower:
                return "f.payers_60m"
            return "f.senders_to_cp_60m"

    if "transfers" in clause_lower and "first paid" in clause_lower and "90 minute" in clause_lower:
        return "f.out_new_sum_90m"
    if "largest" in clause_lower and "transfer" in clause_lower and "60 minute" in clause_lower:
        return "f.tr_max_60m"
    if ("transfers or logins" in clause_lower or "logins or transfers" in clause_lower):
        if "different" in clause_lower and "customer" in clause_lower and "60 minute" in clause_lower:
            return "f.dev_people_60m"
        if "sum" in clause_lower and "60 minute" in clause_lower:
            return "f.cust_amt_60m"
    if "different" in clause_lower and "device" in clause_lower and "60 minute" in clause_lower:
        return "f.devices_60m"
    if "10000" in clause_lower and "device" in clause_lower and "60 minute" in clause_lower:
        return "f.dev_big_60m"

    # 8. Latest field features
    if "latest" in clause_lower or "last" in clause_lower:
        if "memo" in clause_lower:
            if "cash-out" in clause_lower or "cashout" in clause_lower:
                return "f.last_out_memo"
            return "f.last_memo"
        if "reset" in clause_lower and "method" in clause_lower:
            return "f.last_reset_method"
        if "new device" in clause_lower or "device change" in clause_lower:
            return "f.new_device"

    # 9. Built-in facts
    if "never paid before" in clause_lower or "payee is new" in clause_lower or "new payee" in clause_lower:
        return "counterparty.is_new"
    if "confirmed" in clause_lower and "fraud" in clause_lower:
        return "counterparty.confirmed_fraud"
    if "days ago" in clause_lower and "first paid" in clause_lower:
        return "counterparty.first_seen_days"
    if "percentage" in clause_lower or "percent" in clause_lower or "monthly average" in clause_lower:
        return "txn.amount_pct_of_monthly_avg"
    if "dhaka" in clause_lower and "hour" in clause_lower:
        return "txn.hour"
    if "home" in clause_lower and ("place" in clause_lower or "city" in clause_lower or "geo" in clause_lower):
        return "txn.geo_is_home"
    if "available balance" in clause_lower or "could still spend" in clause_lower:
        return "account.balance"

    # 10. Event fields
    if "segment" in clause_lower or "elderly customer" in clause_lower or "student" in clause_lower or "salaried" in clause_lower or "business" in clause_lower or "expat" in clause_lower:
        return "event.customer.segment"
    if "age band" in clause_lower or "aged " in clause_lower:
        return "event.customer.age_band"
    if "account was opened" in clause_lower or "account age" in clause_lower:
        return "event.customer.account_age_days"
    if "last activity" in clause_lower or "last active" in clause_lower:
        return "event.customer.last_active_days"
    if "average monthly outgoing" in clause_lower:
        return "event.customer.avg_monthly_out"
    if "usual city" in clause_lower or "home city" in clause_lower or "usual district" in clause_lower or "home district" in clause_lower:
        return "event.customer.home_geo"
    if "rail" in clause_lower or "sent by rtgs" in clause_lower or "sent by npsb" in clause_lower or "sent by beftn" in clause_lower or "internal transfer" in clause_lower:
        return "event.rail"
    if "memo" in clause_lower:
        return "event.memo"
    if "amount" in clause_lower:
        return "event.amount"
    if "biller" in clause_lower:
        return "event.biller_category"
    if "merchant" in clause_lower:
        if "country" in clause_lower:
            return "event.merchant.country"
        if "category" in clause_lower or "sells" in clause_lower:
            return "event.merchant.category"
        return "event.merchant.id"
    if "entry mode" in clause_lower or "online" in clause_lower or "point of sale" in clause_lower or "pos" in clause_lower:
        return "event.entry_mode"
    if "country" in clause_lower and "remittance" in clause_lower:
        return "event.source_country"
    if "salary" in clause_lower and "paid" in clause_lower:
        return "event.source"
    if "date" in clause_lower and "first paid" in clause_lower:
        return "event.counterparty.first_seen"
    if "beneficiary" in clause_lower or "saved payee" in clause_lower:
        if "bank" in clause_lower:
            return "event.beneficiary.bank"
        if "name" in clause_lower:
            return "event.beneficiary.name"
        return "event.beneficiary.account_id"
    if "payee" in clause_lower:
        if "bank" in clause_lower:
            return "event.counterparty.bank"
        if "name" in clause_lower:
            return "event.counterparty.name"
        return "event.counterparty.account_id"
    if "login worked" in clause_lower or "login succeeded" in clause_lower:
        return "event.success"
    if "old device" in clause_lower or "device before" in clause_lower:
        return "event.old_device_id"
    if "new device" in clause_lower or "device after" in clause_lower:
        return "event.new_device_id"
    if "card" in clause_lower and ("used" in clause_lower or "id" in clause_lower):
        return "event.card_id"
    if "agent" in clause_lower:
        return "event.agent_id"
    if "verdict" in clause_lower:
        return "event.verdict"
    if "ref_seq" in clause_lower or "earlier event" in clause_lower:
        return "event.ref_seq"
    if "city" in clause_lower or "district" in clause_lower or "place" in clause_lower:
        return "event.geo"
    if "device" in clause_lower:
        return "event.device_id"
    if "method" in clause_lower:
        return "event.method"
    if "customer" in clause_lower and "id" in clause_lower:
        return "event.customer.id"
    if "account" in clause_lower and "id" in clause_lower:
        return "event.account_id"
    if "transfer" in clause_lower or "cash-out" in clause_lower or "card payment" in clause_lower or "bill payment" in clause_lower:
        return "event.type"

    return "unknown.fact"


def _parse_leaf(clause: str, quotes: list[str]) -> dict[str, Any]:
    c = clause.strip().rstrip(".")
    # Strip filler prefixes
    c = re.sub(r"^(?:on top of both of those\s+|on top of that\s+|also\s+)", "", c, flags=re.I).strip()
    cl = c.lower()

    # Special shorthand event-type / enum predicates
    if re.search(r"(?:it['’]?s|this is) a transfer to a payee (?:they|this customer) (?:have|has) never paid before", cl):
        return {"fact": "counterparty.is_new", "op": "eq", "value": True}
    if re.search(r"\baged 60 or more\b", cl):
        return {"fact": "event.customer.age_band", "op": "eq", "value": "60+"}
    if re.search(r"^it['’]?s a (transfer|mfs cash-out|card payment|bill payment)\b", cl):
        for p, k in _EVENT_TYPE_PHRASES:
            if p in cl:
                return {"fact": "event.type", "op": "eq", "value": k}
    if re.search(r"^(?:the customer is |for )?(elderly|salaried|student|business|general)\s+customer", cl):
        for seg in ("ELDERLY", "SALARIED", "STUDENT", "BUSINESS", "GENERAL"):
            if seg.lower() in cl:
                return {"fact": "event.customer.segment", "op": "eq", "value": seg}
    m_seg = re.search(r"\bsegment\s+(STUDENT|SALARIED|BUSINESS|ELDERLY|EXPAT_FAMILY|GENERAL)\b", c, re.I)
    if m_seg:
        return {"fact": "event.customer.segment", "op": "eq", "value": m_seg.group(1).upper()}
    if "sent by " in cl:
        for r in ("RTGS", "NPSB", "BEFTN", "INTERNAL"):
            if r.lower() in cl:
                return {"fact": "event.rail", "op": "eq", "value": r}

    fact = _identify_fact(cl)

    if "is missing or null" in cl:
        return {"fact": fact, "op": "is_missing"}

    # contains_any
    m_ca = re.search(r"contains\s+any\s+of\s+these,\s*ignoring\s+case\s*:\s*(.+)$", c, re.I)
    if m_ca:
        vals = _parse_value_list(m_ca.group(1), quotes)
        return {"fact": fact, "op": "contains_any", "value": vals}

    # in / not_in
    m_in = re.search(r"\bis\s+one\s+of(?:\s+these)?\s*:?\s*(.+)$", c, re.I)
    if m_in:
        if "empty list" in m_in.group(1).lower():
            return {"fact": fact, "op": "in", "value": []}
        return {"fact": fact, "op": "in", "value": _parse_value_list(m_in.group(1), quotes)}

    m_nin = re.search(r"\bis\s+none\s+of(?:\s+these)?\s*:?\s*(.+)$", c, re.I)
    if m_nin:
        if "empty list" in m_nin.group(1).lower():
            return {"fact": fact, "op": "not_in", "value": []}
        return {"fact": fact, "op": "not_in", "value": _parse_value_list(m_nin.group(1), quotes)}

    # neq
    m_neq = re.search(r"\b(?:is\s+not\s+equal\s+to|is\s+something\s+other\s+than)\s+(.+)$", c, re.I)
    if m_neq:
        return {"fact": fact, "op": "neq", "value": _parse_value_token(m_neq.group(1), quotes)}

    # Numeric comparisons
    m_lte_suf = re.search(r"(-?\d+)\s*(?:taka|minutes|minute|days)?\s*(?:ago\s+)?or\s+less\b", c, re.I)
    if m_lte_suf:
        return {"fact": fact, "op": "lte", "value": int(m_lte_suf.group(1))}
    m_lte_pre = re.search(r"\bno\s+more\s+than\s+(-?\d+)\b", c, re.I)
    if m_lte_pre:
        return {"fact": fact, "op": "lte", "value": int(m_lte_pre.group(1))}

    m_gte_suf = re.search(r"(-?\d+)\s*(?:taka|minutes|minute|days|times)?\s*(?:ago\s+)?or\s+more\b", c, re.I)
    if m_gte_suf:
        return {"fact": fact, "op": "gte", "value": int(m_gte_suf.group(1))}
    m_gte_pre = re.search(r"\bat\s+least\s+(-?\d+)\b", c, re.I)
    if m_gte_pre:
        return {"fact": fact, "op": "gte", "value": int(m_gte_pre.group(1))}

    m_gt = re.search(r"\bmore\s+than\s+(-?\d+)\b", c, re.I)
    if m_gt:
        return {"fact": fact, "op": "gt", "value": int(m_gt.group(1))}
    m_lt = re.search(r"\bless\s+than\s+(-?\d+)\b", c, re.I)
    if m_lt:
        return {"fact": fact, "op": "lt", "value": int(m_lt.group(1))}

    # eq: check explicit 'equals' / 'is equal to' before bare 'is' (which can appear inside fact descriptions like 'whether the payee is new')
    m_eq = re.search(r"\b(?:equals|is\s+equal\s+to)\s+(.+)$", c, re.I)
    if not m_eq:
        m_eq = re.search(r"^.*\bis\s+(.+)$", c, re.I)
    if m_eq:
        return {"fact": fact, "op": "eq", "value": _parse_value_token(m_eq.group(1), quotes)}

    return {"fact": fact, "op": "eq", "value": True}


def _parse_condition(cond_str: str, quotes: list[str]) -> dict[str, Any]:
    s = cond_str.strip().rstrip(".")
    sl = s.lower()

    if "all of an empty list of conditions" in sl:
        return {"all": []}
    if "any of an empty list of conditions" in sl:
        return {"any": []}

    # "it is not the case that ..."
    m_not = re.match(r"^it\s+is\s+not\s+the\s+case\s+that\s+(.+)$", s, re.I)
    if m_not:
        return {"not": _parse_condition(m_not.group(1), quotes)}

    # "three things come together: ..." / "all of these (are met): ..."
    def _split_list_body(body_str: str, conj: str) -> list[str]:
        if ";" in body_str:
            return _split_top_level(body_str, rf";\s*(?:{conj}\s+)?")
        # Protect trailing value-list clauses like "contains any of these, ignoring case: X, Y, Z" or "is one of these: X, Y"
        items: list[str] = []
        depth = 0
        in_val_list = False
        last = 0
        i = 0
        while i < len(body_str):
            ch = body_str[i]
            if ch == "(":
                depth += 1
            elif ch == ")" and depth > 0:
                depth -= 1
            elif depth == 0:
                if re.match(r"(?:contains\s+any\s+of\s+these,\s*ignoring\s+case\s*:|is\s+(?:one|none)\s+of(?:\s+these)?\s*:)", body_str[i:], re.I):
                    in_val_list = True
                if not in_val_list:
                    m_sep = re.match(rf",\s*(?:{conj}\s+)?", body_str[i:], re.I)
                    if m_sep:
                        items.append(body_str[last:i].strip())
                        i += m_sep.end()
                        last = i
                        continue
            i += 1
        items.append(body_str[last:].strip())
        items = [x for x in items if x]
        if len(items) == 1:
            return _split_top_level(body_str, rf"\s+{conj}\s+(?!(?:more|less)\b)")
        return items

    m_all_colon = re.match(
        r"^(?:all\s+of\s+these(?:\s+are\s+(?:met|true))?|(?:\w+)\s+things(?:\s+come\s+together)?)\s*:\s*(.+)$",
        s,
        re.I,
    )
    if m_all_colon:
        items = _split_list_body(m_all_colon.group(1), "and")
        return {"all": [_parse_condition(x, quotes) for x in items]}

    m_any_colon = re.match(r"^(?:any\s+(?:one\s+)?of\s+these(?:\s+are\s+(?:met|true))?)\s*:\s*(.+)$", s, re.I)
    if m_any_colon:
        items = _split_list_body(m_any_colon.group(1), "or")
        return {"any": [_parse_condition(x, quotes) for x in items]}

    # Check top-level ", and (?:on top of both of those )?" / " and " vs "either ... or ..."
    # Split carefully: if starts with "either ", strip and split on " or "
    if re.match(r"^either\s+", s, re.I):
        rest = re.sub(r"^either\s+", "", s, flags=re.I)
        parts = _split_top_level(rest, r"\s+or\s+(?!(?:more|less)\b)")
        if len(parts) > 1:
            return {"any": [_parse_condition(p, quotes) for p in parts]}

    if re.match(r"^both\s+", s, re.I):
        rest = re.sub(r"^both\s+", "", s, flags=re.I)
        parts = _split_top_level(rest, r"\s+and\s+")
        if len(parts) > 1:
            return {"all": [_parse_condition(p, quotes) for p in parts]}

    # Split top-level ", and " (avoiding splitting inside "either ... or ...")
    and_parts = _split_top_level(s, r",\s+and\s+(?:on\s+top\s+of\s+both\s+of\s+those\s+)?")
    if len(and_parts) > 1:
        return {"all": [_parse_condition(p, quotes) for p in and_parts]}

    # Split top-level ", or "
    or_parts = _split_top_level(s, r",\s+or\s+(?!(?:more|less)\b)")
    if len(or_parts) > 1:
        return {"any": [_parse_condition(p, quotes) for p in or_parts]}

    # If no ", and ", check " and " (only if no "either " in the phrase)
    if "either " not in sl:
        and_parts2 = _split_top_level(s, r"\s+and\s+")
        if len(and_parts2) > 1:
            return {"all": [_parse_condition(p, quotes) for p in and_parts2]}

    return _parse_leaf(s, quotes)


def compile_rule_deterministic(rule: dict[str, Any]) -> Optional[dict[str, Any]]:
    try:
        then, stop, cond_str = _extract_outcome_and_cond(rule["text"])
        masked, quotes = _mask_quotes(cond_str)
        when = _parse_condition(masked, quotes)
        # Ensure we handle the Night 0 exact shapes cleanly:
        # Specifically handle "it's a transfer to a payee they have never paid before" -> counterparty.is_new == true
        return validate_compiled_rule({
            "id": rule["id"],
            "when": when,
            "then": then,
            "stop": stop,
        }, rule["id"])
    except Exception:
        return None


# ---------------------------------------------------------------------------
# RuleCompiler with Thread-Safe Cache + Gemini API + Deterministic Fallback
# ---------------------------------------------------------------------------

class CompilationError(Exception):
    pass


def _collect_ast_facts(cond: dict[str, Any]) -> set[str]:
    out: set[str] = set()
    if "fact" in cond:
        out.add(cond["fact"])
    elif "all" in cond:
        for c in cond["all"]:
            out |= _collect_ast_facts(c)
    elif "any" in cond:
        for c in cond["any"]:
            out |= _collect_ast_facts(c)
    elif "not" in cond:
        out |= _collect_ast_facts(cond["not"])
    return out


class RuleCompiler:
    def __init__(
        self,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
        timeout_sec: float = 5.5,
    ) -> None:
        self._api_key = api_key if api_key is not None else os.environ.get("GEMINI_API_KEY", "").strip()
        self._model = model or os.environ.get("GEMINI_MODEL", GEMINI_MODEL_DEFAULT).strip() or GEMINI_MODEL_DEFAULT
        self._timeout_sec = timeout_sec
        self._lock = threading.Lock()
        self._cache: dict[str, dict[str, Any]] = {}  # rule text -> {"when": ..., "then": ..., "stop": ...}

    def compile_ruleset(self, ruleset: dict[str, Any]) -> list[dict[str, Any]]:
        raw_rules = ruleset.get("rules", [])
        if not raw_rules:
            return []

        results: dict[str, dict[str, Any]] = {}
        uncached: list[dict[str, Any]] = []

        with self._lock:
            for r in raw_rules:
                cached = self._cache.get(r["text"])
                if cached is not None:
                    results[r["id"]] = {
                        "id": r["id"],
                        "priority": r["priority"],
                        "enabled": bool(r["enabled"]),
                        "when": cached["when"],
                        "then": cached["then"],
                        "stop": cached["stop"],
                    }
                else:
                    uncached.append(r)

        if uncached:
            compiled_uncached = self._compile_batch(uncached)
            with self._lock:
                for r, comp in zip(uncached, compiled_uncached):
                    self._cache[r["text"]] = {
                        "when": comp["when"],
                        "then": comp["then"],
                        "stop": comp["stop"],
                    }
                    results[r["id"]] = {
                        "id": r["id"],
                        "priority": r["priority"],
                        "enabled": bool(r["enabled"]),
                        "when": comp["when"],
                        "then": comp["then"],
                        "stop": comp["stop"],
                    }

        ordered = [results[r["id"]] for r in raw_rules]
        ordered.sort(key=lambda x: (x["priority"], x["id"]))
        return ordered

    def _compile_batch(self, rules: list[dict[str, Any]]) -> list[dict[str, Any]]:
        by_id: dict[str, dict[str, Any]] = {}

        if self._api_key:
            gemini_res = self._call_gemini(rules)
            if gemini_res is not None:
                for item in gemini_res:
                    if isinstance(item, dict) and "id" in item:
                        rid = item["id"]
                        validated = validate_compiled_rule(item, rid)
                        if validated is not None:
                            by_id[rid] = validated

        # Cross-check Gemini AST against deterministic §1.7 parser; fall back cleanly on hallucinated/dropped keywords
        compiled_list: list[dict[str, Any]] = []
        for r in rules:
            rid = r["id"]
            det = compile_rule_deterministic(r)
            if rid in by_id:
                gem = by_id[rid]
                if det is not None:
                    det_facts = _collect_ast_facts(det["when"])
                    gem_facts = _collect_ast_facts(gem["when"])
                    det_all_known = all(f in ALL_KNOWN_KEYWORDS for f in det_facts)
                    gem_has_unknown = any(f not in ALL_KNOWN_KEYWORDS for f in gem_facts)
                    if det_all_known and (gem_has_unknown or bool(det_facts - gem_facts)):
                        compiled_list.append(det)
                        continue
                compiled_list.append(gem)
                continue
            if det is None:
                raise CompilationError(f"Failed to compile rule {rid}")
            compiled_list.append(det)
        return compiled_list

    def _call_gemini(self, rules: list[dict[str, Any]]) -> Optional[list[dict[str, Any]]]:
        models_to_try = [self._model]
        if self._model != "gemini-2.5-flash-lite":
            models_to_try.append("gemini-2.5-flash-lite")

        payload_rules = [{"id": r["id"], "text": r["text"]} for r in rules]
        user_prompt = (
            "Compile each rule below into the exact JSON AST format.\n"
            "Rules:\n"
            + json.dumps(payload_rules, ensure_ascii=False)
        )

        timeouts = [min(4.0, self._timeout_sec), 2.5]
        for model_name, timeout_val in zip(models_to_try, timeouts):
            url = (
                f"https://generativelanguage.googleapis.com/v1beta/models/"
                f"{model_name}:generateContent?key={self._api_key}"
            )
            gen_cfg: dict[str, Any] = {
                "temperature": 0.0,
                "responseMimeType": "application/json",
            }
            if "2.5" in model_name:
                budget = 0 if "lite" in model_name else 512
                gen_cfg["thinkingConfig"] = {"thinkingBudget": budget}
            body = {
                "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
                "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
                "generationConfig": gen_cfg,
            }
            req = urllib.request.Request(
                url,
                data=json.dumps(body).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=timeout_val) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                text = data["candidates"][0]["content"]["parts"][0]["text"]
                parsed = json.loads(text)
                if isinstance(parsed, dict) and isinstance(parsed.get("rules"), list):
                    return parsed["rules"]
                if isinstance(parsed, list):
                    return parsed
            except (urllib.error.URLError, TimeoutError, KeyError, IndexError, ValueError, json.JSONDecodeError):
                continue
        return None
