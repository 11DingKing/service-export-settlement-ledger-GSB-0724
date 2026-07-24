import pytest
from decimal import Decimal
from app.services.decimal_utils import D
from app.services.discount import calculate_tiered_discount, calculate_sla_penalty
from app.models.contract import DiscountTier, SLAPenaltyRule


def make_tier(lower, upper, pct, sort_order=0):
    t = DiscountTier()
    t.lower_bound = D(lower)
    t.upper_bound = D(upper) if upper is not None else None
    t.discount_percentage = D(pct)
    t.sort_order = sort_order
    return t


def make_sla_rule(metric, threshold, ptype, value, desc=None, breach_direction="below"):
    r = SLAPenaltyRule()
    r.metric_name = metric
    r.threshold = D(threshold)
    r.penalty_type = ptype
    r.penalty_value = D(value)
    r.breach_direction = breach_direction
    r.description = desc
    return r


class TestTieredDiscount:
    def test_single_tier_full_amount(self):
        tiers = [make_tier("0", None, "5")]
        discount = calculate_tiered_discount(D("10000"), tiers)
        assert discount == D("500.000000")

    def test_two_tiers_progressive(self):
        tiers = [
            make_tier("0", "5000", "0", 0),
            make_tier("5000", "20000", "5", 1),
            make_tier("20000", None, "10", 2),
        ]
        discount = calculate_tiered_discount(D("30000"), tiers)
        tier2_discount = D("15000") * D("0.05")
        tier3_discount = D("10000") * D("0.10")
        expected = round(tier2_discount + tier3_discount, 6)
        assert discount == D(str(expected))

    def test_no_tiers_zero_discount(self):
        assert calculate_tiered_discount(D("1000"), []) == D("0")

    def test_tier_below_first_bound(self):
        tiers = [make_tier("5000", None, "10")]
        assert calculate_tiered_discount(D("3000"), tiers) == D("0")


class TestSLAPenalty:
    def test_percentage_penalty(self):
        rules = [make_sla_rule("uptime", "99.9", "percentage", "5")]
        penalty = calculate_sla_penalty(D("10000"), rules, {"uptime": D("99.5")})
        assert penalty == D("500.000000")

    def test_no_breach_no_penalty(self):
        rules = [make_sla_rule("uptime", "99.9", "percentage", "5")]
        penalty = calculate_sla_penalty(D("10000"), rules, {"uptime": D("99.99")})
        assert penalty == D("0")

    def test_fixed_penalty(self):
        rules = [make_sla_rule("response_time_ms", "500", "fixed", "1000", breach_direction="above")]
        penalty = calculate_sla_penalty(D("10000"), rules, {"response_time_ms": D("750")})
        assert penalty == D("1000.000000")

    def test_per_unit_penalty(self):
        rules = [make_sla_rule("downtime_min", "0", "per_unit", "50", breach_direction="above")]
        penalty = calculate_sla_penalty(D("10000"), rules, {"downtime_min": D("120")})
        assert penalty == D("6000.000000")

    def test_metric_not_provided_no_penalty(self):
        rules = [make_sla_rule("uptime", "99.9", "percentage", "5")]
        penalty = calculate_sla_penalty(D("10000"), rules, {})
        assert penalty == D("0")
