from decimal import Decimal

from app.models.contract import DiscountTier, SLAPenaltyRule
from app.services.decimal_utils import D, percentage_of, round_money, safe_mul, safe_sub, ZERO


def calculate_tiered_discount(
    gross_amount: Decimal,
    tiers: list[DiscountTier],
) -> Decimal:
    amount = D(gross_amount)
    total_discount = ZERO
    sorted_tiers = sorted(tiers, key=lambda t: t.lower_bound)

    for tier in sorted_tiers:
        lower = D(tier.lower_bound)
        upper = D(tier.upper_bound) if tier.upper_bound is not None else None
        rate = D(tier.discount_percentage)

        if upper is not None:
            tier_amount = max(ZERO, min(amount, upper) - lower)
        else:
            tier_amount = max(ZERO, amount - lower)

        if tier_amount > ZERO:
            total_discount += percentage_of(tier_amount, rate)

    return round_money(total_discount)


def calculate_sla_penalty(
    base_amount: Decimal,
    rules: list[SLAPenaltyRule],
    actual_metrics: dict[str, Decimal],
) -> Decimal:
    total_penalty = ZERO
    base = D(base_amount)

    for rule in rules:
        metric_name = rule.metric_name
        if metric_name not in actual_metrics:
            continue

        actual = D(actual_metrics[metric_name])
        threshold = D(rule.threshold)
        penalty_value = D(rule.penalty_value)
        direction = getattr(rule, "breach_direction", "below")

        if direction == "above":
            breach_amount = max(ZERO, actual - threshold)
        else:
            breach_amount = max(ZERO, threshold - actual)

        if breach_amount > ZERO:
            if rule.penalty_type == "percentage":
                total_penalty += percentage_of(base, penalty_value)
            elif rule.penalty_type == "fixed":
                total_penalty += penalty_value
            elif rule.penalty_type == "per_unit":
                total_penalty += safe_mul(breach_amount, penalty_value)

    return round_money(total_penalty)
