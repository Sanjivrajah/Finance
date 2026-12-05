"""6-rule Policy Gate matching the Policy rules UI (Red / Amber / Green).

Rules run top to bottom (``order_index``); the first matching *enabled* rule decides the tier.
Fail-safe fallback: anything unmatched defaults to ``amber`` (wait for owner).

Rule keys and their ``params``:

=====================  =====  =============================================
rule_key               tier   params
=====================  =====  =============================================
possible_duplicate     red    ``window_days``
three_way_mismatch     red    ``max_diff_sen``
big_amounts            amber  ``over_sen``
talking_to_outsiders   amber  (none)
price_creep            amber  ``pct``
confident_and_small    green  ``min_confidence``, ``max_amount_sen``
=====================  =====  =============================================

The gate is pure (no DB access): callers load the workspace's ``policy_rules`` rows and pass them
in as :class:`RuleSpec` objects. When no rules are passed the built-in defaults are used.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

Tier = Literal["red", "amber", "green"]

RULE_KEYS = (
    "possible_duplicate",
    "three_way_mismatch",
    "big_amounts",
    "talking_to_outsiders",
    "price_creep",
    "confident_and_small",
)


@dataclass(frozen=True)
class PolicyFacts:
    amount_sen: int
    confidence: float = 1.0  # 0.0 to 1.0
    is_duplicate: bool = False
    three_way_diff_sen: int = 0
    is_external_message: bool = False
    unit_price_variance_pct: float = 0.0
    requires_owner_input: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "amount_sen": self.amount_sen,
            "confidence": self.confidence,
            "is_duplicate": self.is_duplicate,
            "three_way_diff_sen": self.three_way_diff_sen,
            "is_external_message": self.is_external_message,
            "unit_price_variance_pct": self.unit_price_variance_pct,
            "requires_owner_input": self.requires_owner_input,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PolicyFacts:
        return cls(
            amount_sen=int(data.get("amount_sen", 0)),
            confidence=float(data.get("confidence", 1.0)),
            is_duplicate=bool(data.get("is_duplicate", False)),
            three_way_diff_sen=int(data.get("three_way_diff_sen", 0)),
            is_external_message=bool(data.get("is_external_message", False)),
            unit_price_variance_pct=float(data.get("unit_price_variance_pct", 0.0)),
            requires_owner_input=bool(data.get("requires_owner_input", False)),
        )


@dataclass(frozen=True)
class PolicyConfig:
    """Default thresholds (also used to seed ``policy_rules``)."""

    duplicate_window_days: int = 30
    three_way_diff_max_sen: int = 100  # RM 1.00
    big_amount_sen: int = 200_000  # RM 2,000.00
    price_creep_pct: float = 10.0
    auto_min_confidence: float = 0.92
    auto_max_amount_sen: int = 20_000  # RM 200.00
    safety_buffer_sen: int = 3_000_000  # RM 30,000.00


@dataclass(frozen=True)
class RuleSpec:
    rule_key: str
    tier: Tier
    name: str
    order_index: int
    params: dict[str, Any] = field(default_factory=dict)
    enabled: bool = True
    id: int | None = None


@dataclass(frozen=True)
class PolicyDecision:
    tier: Tier
    rule_key: str
    reason: str
    rule_id: int | None = None
    rule_name: str = "Anything else"
    order_index: int | None = None

    def approval_metadata(self) -> dict[str, Any]:
        return {
            "rule_key": self.rule_key,
            "rule_reason": self.reason,
            "rule_name": self.rule_name,
            "order_index": self.order_index,
        }

    @property
    def approval_status(self) -> str:
        """Map tier to the approvals/transactions status vocabulary."""
        return {"red": "blocked", "amber": "needs_approval", "green": "auto_posted"}[self.tier]


def default_rules(cfg: PolicyConfig | None = None) -> list[RuleSpec]:
    c = cfg or PolicyConfig()
    return [
        RuleSpec("possible_duplicate", "red", "Possible duplicate", 1, {"window_days": c.duplicate_window_days}),
        RuleSpec("three_way_mismatch", "red", "3-way totals disagree", 2, {"max_diff_sen": c.three_way_diff_max_sen}),
        RuleSpec("big_amounts", "amber", "Big amounts", 3, {"over_sen": c.big_amount_sen}),
        RuleSpec("talking_to_outsiders", "amber", "Talking to outsiders", 4, {}),
        RuleSpec("price_creep", "amber", "Price creep", 5, {"pct": c.price_creep_pct}),
        RuleSpec(
            "confident_and_small",
            "green",
            "Confident & small",
            6,
            {"min_confidence": c.auto_min_confidence, "max_amount_sen": c.auto_max_amount_sen},
        ),
    ]


def _rm(sen: int | float) -> str:
    return f"RM {sen / 100:,.2f}"


def rm_short(sen: int | float) -> str:
    """Threshold style: ``RM 2,000`` for whole ringgit, ``RM 1.50`` otherwise."""
    return f"RM {sen / 100:,.0f}" if int(sen) % 100 == 0 else _rm(sen)


def _match(rule: RuleSpec, facts: PolicyFacts) -> str | None:
    """Return a plain-English reason if ``rule`` matches ``facts``, else ``None``."""
    p = rule.params
    key = rule.rule_key
    if key == "possible_duplicate":
        if facts.is_duplicate:
            days = int(p.get("window_days", 30))
            return f"Same supplier and same amount (or same invoice number) within {days} days."
        return None
    if key == "three_way_mismatch":
        limit = int(p.get("max_diff_sen", 100))
        if abs(facts.three_way_diff_sen) > limit:
            return f"3-way totals disagree by {_rm(abs(facts.three_way_diff_sen))} (limit {rm_short(limit)})."
        return None
    if key == "big_amounts":
        cap = int(p.get("over_sen", 200_000))
        if facts.amount_sen > cap:
            return f"Amount {_rm(facts.amount_sen)} is over your {rm_short(cap)} cap."
        return None
    if key == "talking_to_outsiders":
        if facts.is_external_message:
            return "Susun AI wants to message a customer or supplier."
        return None
    if key == "price_creep":
        pct = float(p.get("pct", 10.0))
        if facts.unit_price_variance_pct > pct:
            return f"Unit price is {facts.unit_price_variance_pct:.1f}% above quotation (limit {pct:g}%)."
        return None
    if key == "confident_and_small":
        min_conf = float(p.get("min_confidence", 0.92))
        max_amt = int(p.get("max_amount_sen", 20_000))
        if facts.is_external_message or facts.requires_owner_input:
            return None
        if facts.confidence >= min_conf and 0 < facts.amount_sen < max_amt:
            return (
                f"Read with {facts.confidence:.0%} confidence (≥ {min_conf:.0%}) "
                f"and under {rm_short(max_amt)}, so it was posted automatically."
            )
        return None
    return None


def evaluate_policy(
    facts: PolicyFacts,
    config: PolicyConfig | None = None,
    *,
    rules: Sequence[RuleSpec] | None = None,
) -> PolicyDecision:
    """Run enabled rules top to bottom; first match wins; otherwise amber fallback."""
    ordered = sorted(rules if rules is not None else default_rules(config), key=lambda r: r.order_index)
    for rule in ordered:
        if not rule.enabled:
            continue
        reason = _match(rule, facts)
        if reason is not None:
            return PolicyDecision(
                tier=rule.tier,
                rule_key=rule.rule_key,
                reason=reason,
                rule_id=rule.id,
                rule_name=rule.name,
                order_index=rule.order_index,
            )
    return PolicyDecision(
        tier="amber",
        rule_key="fallback",
        reason="Didn't match an automatic rule, so it waits for you.",
    )


def validate_rule_params(rule_key: str, params: dict[str, Any]) -> dict[str, Any]:
    """Validate & normalise editable threshold chips. Raises ``ValueError`` on bad input."""
    allowed: dict[str, dict[str, tuple[type, float, float]]] = {
        "possible_duplicate": {"window_days": (int, 1, 365)},
        "three_way_mismatch": {"max_diff_sen": (int, 0, 10_000_000)},
        "big_amounts": {"over_sen": (int, 100, 1_000_000_000)},
        "talking_to_outsiders": {},
        "price_creep": {"pct": (float, 0.5, 100)},
        "confident_and_small": {"min_confidence": (float, 0.5, 1.0), "max_amount_sen": (int, 100, 10_000_000)},
    }
    if rule_key not in allowed:
        raise ValueError(f"Unknown rule '{rule_key}'")
    spec = allowed[rule_key]
    out: dict[str, Any] = {}
    for name, value in params.items():
        if name not in spec:
            raise ValueError(f"'{name}' is not editable on rule '{rule_key}'")
        typ, lo, hi = spec[name]
        if typ is int and isinstance(value, float) and not value.is_integer():
            raise ValueError(f"'{name}' must be a whole number")
        try:
            num = typ(value)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError(f"'{name}' must be a number") from exc
        if isinstance(value, bool) or not (lo <= num <= hi):
            raise ValueError(f"'{name}' must be between {lo:g} and {hi:g}")
        out[name] = num
    return out
