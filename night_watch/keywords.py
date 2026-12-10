"""Keyword table definitions and metadata from Night Watch Rule Language §2."""

from dataclasses import dataclass
from typing import Optional, Tuple

EVENT_TYPES = frozenset({
    "ANALYST_VERDICT",
    "BENEFICIARY_ADD",
    "BILL_PAY",
    "CARD_TXN",
    "DEVICE_CHANGE",
    "LOGIN",
    "MFS_CASHOUT",
    "PASSWORD_RESET",
    "REMITTANCE_IN",
    "RULES_UPDATE",
    "SALARY_CREDIT",
    "SESSION_END",
    "SESSION_START",
    "SIM_SWAP",
    "TRANSFER",
})

MONEY_IN_TYPES = frozenset({"SALARY_CREDIT", "REMITTANCE_IN"})
MONEY_OUT_TYPES = frozenset({"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"})
MONEY_TYPES = MONEY_IN_TYPES | MONEY_OUT_TYPES

RULE_EVENT_TYPES = frozenset({
    "LOGIN",
    "DEVICE_CHANGE",
    "SIM_SWAP",
    "PASSWORD_RESET",
    "BENEFICIARY_ADD",
    "TRANSFER",
    "MFS_CASHOUT",
    "CARD_TXN",
    "BILL_PAY",
    "SALARY_CREDIT",
    "REMITTANCE_IN",
    "ANALYST_VERDICT",
})

VALID_RAILS = frozenset({"NPSB", "BEFTN", "RTGS", "INTERNAL"})
VALID_ENTRY_MODES = frozenset({"ONLINE", "POS"})
VALID_VERDICTS = frozenset({"FRAUD", "LEGIT"})
VALID_SEGMENTS = frozenset({
    "STUDENT",
    "SALARIED",
    "BUSINESS",
    "ELDERLY",
    "EXPAT_FAMILY",
    "GENERAL",
})
VALID_AGE_BANDS = frozenset({"18-25", "26-35", "36-45", "46-59", "60+"})

VALID_DECISIONS = frozenset({"APPROVE", "HOLD", "DECLINE"})
VALID_REASONS = frozenset({
    "ACCOUNT_TAKEOVER",
    "MULE_ACTIVITY",
    "SOCIAL_ENGINEERING_SCAM",
    "CARD_TESTING",
    "DORMANT_REACTIVATION",
    "NONE",
})
VALID_OPERATORS = frozenset({
    "eq",
    "neq",
    "gt",
    "gte",
    "lt",
    "lte",
    "in",
    "not_in",
    "contains_any",
    "is_missing",
})

EVENT_FIELDS = frozenset({
    "event.type",
    "event.amount",
    "event.account_id",
    "event.customer.id",
    "event.customer.segment",
    "event.customer.age_band",
    "event.customer.account_age_days",
    "event.customer.last_active_days",
    "event.customer.avg_monthly_out",
    "event.customer.home_geo",
    "event.geo",
    "event.device_id",
    "event.rail",
    "event.memo",
    "event.counterparty.account_id",
    "event.counterparty.bank",
    "event.counterparty.name",
    "event.counterparty.first_seen",
    "event.agent_id",
    "event.card_id",
    "event.merchant.id",
    "event.merchant.category",
    "event.merchant.country",
    "event.entry_mode",
    "event.biller_category",
    "event.source",
    "event.source_country",
    "event.success",
    "event.old_device_id",
    "event.new_device_id",
    "event.method",
    "event.beneficiary.account_id",
    "event.beneficiary.bank",
    "event.beneficiary.name",
    "event.ref_seq",
    "event.verdict",
})

BUILTIN_FACTS = frozenset({
    "account.balance",
    "txn.hour",
    "txn.geo_is_home",
    "txn.amount_pct_of_monthly_avg",
    "counterparty.is_new",
    "counterparty.first_seen_days",
    "counterparty.confirmed_fraud",
    "counterparty.mins_since_beneficiary_add",
})


@dataclass(frozen=True)
class FeatureSpec:
    name: str
    event_types: Tuple[str, ...]
    key_path: str
    agg: str  # count, sum, max, nunique, mins_since, latest_field
    window_mins: Optional[int] = None
    include_current: bool = False
    value_path: Optional[str] = None
    filter_kind: Optional[str] = None  # success_false, success_true, amount_gte_10000, amount_lte_100, new_cp
    default_if_empty: Optional[int] = 0


def _build_features() -> dict[str, FeatureSpec]:
    specs: list[FeatureSpec] = [
        FeatureSpec("f.agents_90m", ("MFS_CASHOUT",), "account_id", "nunique", 90, True, "agent_id", None, 0),
        FeatureSpec("f.bills_20m", ("BILL_PAY",), "account_id", "count", 20, False, None, None, 0),
        FeatureSpec("f.card_30m", ("CARD_TXN",), "card_id", "count", 30, False, None, None, 0),
        FeatureSpec("f.card_cnt_5m", ("CARD_TXN",), "card_id", "count", 5, False, None, None, 0),
        FeatureSpec("f.card_count_10m", ("CARD_TXN",), "card_id", "count", 10, False, None, None, 0),
        FeatureSpec("f.card_max_120m", ("CARD_TXN",), "card_id", "max", 120, True, "amount", None, None),
        FeatureSpec("f.card_max_30m", ("CARD_TXN",), "card_id", "max", 30, False, "amount", None, None),
        FeatureSpec("f.card_txn_15m", ("CARD_TXN",), "card_id", "count", 15, False, None, None, 0),
        FeatureSpec("f.cash_count_60m", ("MFS_CASHOUT",), "customer.id", "count", 60, False, None, None, 0),
        FeatureSpec("f.cash_max_45m", ("MFS_CASHOUT",), "account_id", "max", 45, False, "amount", None, None),
        FeatureSpec("f.cashouts_10m", ("MFS_CASHOUT",), "account_id", "count", 10, False, None, None, 0),
        FeatureSpec("f.cp_senders_30m", ("TRANSFER",), "counterparty.account_id", "nunique", 30, True, "account_id", None, 0),
        FeatureSpec("f.cust_amt_60m", ("TRANSFER", "LOGIN"), "customer.id", "sum", 60, False, "amount", None, 0),
        FeatureSpec("f.dev_big_60m", ("TRANSFER", "MFS_CASHOUT"), "device_id", "count", 60, False, None, "amount_gte_10000", 0),
        FeatureSpec("f.dev_fail_30m", ("LOGIN",), "device_id", "count", 30, False, None, "success_false", 0),
        FeatureSpec("f.dev_people_60m", ("LOGIN", "TRANSFER"), "device_id", "nunique", 60, False, "customer.id", None, 0),
        FeatureSpec("f.devices_60m", ("LOGIN",), "customer.id", "nunique", 60, False, "device_id", None, 0),
        FeatureSpec("f.failed_25m", ("LOGIN",), "customer.id", "count", 25, False, None, "success_false", 0),
        FeatureSpec("f.last_memo", ("TRANSFER",), "account_id", "latest_field", None, False, "memo", None, None),
        FeatureSpec("f.last_out_memo", ("TRANSFER", "MFS_CASHOUT"), "account_id", "latest_field", None, False, "memo", None, None),
        FeatureSpec("f.last_reset_method", ("PASSWORD_RESET",), "customer.id", "latest_field", None, False, "method", None, None),
        FeatureSpec("f.mins_since_device_change", ("DEVICE_CHANGE",), "customer.id", "mins_since", None, False, None, None, None),
        FeatureSpec("f.mins_since_fail", ("LOGIN",), "customer.id", "mins_since", None, False, None, "success_false", None),
        FeatureSpec("f.mins_since_login", ("LOGIN",), "customer.id", "mins_since", None, False, None, "success_true", None),
        FeatureSpec("f.mins_since_out", ("TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"), "account_id", "mins_since", None, False, None, None, None),
        FeatureSpec("f.mins_since_reset", ("PASSWORD_RESET",), "customer.id", "mins_since", None, False, None, None, None),
        FeatureSpec("f.mins_since_sim_swap", ("SIM_SWAP",), "customer.id", "mins_since", None, False, None, None, None),
        FeatureSpec("f.new_device", ("DEVICE_CHANGE",), "customer.id", "latest_field", None, False, "new_device_id", None, None),
        FeatureSpec("f.out_cnt_60m", ("TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"), "account_id", "count", 60, False, None, None, 0),
        FeatureSpec("f.out_new_sum_90m", ("TRANSFER",), "account_id", "sum", 90, False, "amount", "new_cp", 0),
        FeatureSpec("f.out_sum_30m_inc", ("TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"), "account_id", "sum", 30, True, "amount", None, 0),
        FeatureSpec("f.payers_60m", ("TRANSFER",), "counterparty.account_id", "nunique", 60, False, "account_id", None, 0),
        FeatureSpec("f.senders_15m", ("TRANSFER",), "counterparty.account_id", "nunique", 15, True, "account_id", None, 0),
        FeatureSpec("f.senders_to_cp_60m", ("TRANSFER",), "counterparty.account_id", "nunique", 60, True, "account_id", None, 0),
        FeatureSpec("f.small_card_10m", ("CARD_TXN",), "card_id", "count", 10, False, None, "amount_lte_100", 0),
        FeatureSpec("f.tr_max_60m", ("TRANSFER",), "account_id", "max", 60, False, "amount", None, None),
    ]
    for n in (20, 30, 45, 60):
        specs.append(FeatureSpec(f"f.failed_logins_{n}m", ("LOGIN",), "customer.id", "count", n, False, None, "success_false", 0))
    for n in (10, 15, 20, 25, 30):
        specs.append(FeatureSpec(f"f.out_count_{n}m", ("TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"), "account_id", "count", n, False, None, None, 0))
    for n in (15, 30, 60, 90):
        specs.append(FeatureSpec(f"f.out_sum_{n}m", ("TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"), "account_id", "sum", n, False, "amount", None, 0))
    return {s.name: s for s in specs}


FEATURES: dict[str, FeatureSpec] = _build_features()
ALL_GRADED_FACTS = BUILTIN_FACTS | frozenset(FEATURES.keys())
ALL_KNOWN_KEYWORDS = EVENT_FIELDS | ALL_GRADED_FACTS
