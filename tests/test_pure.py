"""Pure-function tests: billing/rounding/decimal safety. Do NOT require Postgres."""
from __future__ import annotations

from decimal import Decimal as D

import pytest

from app.constants import ChargeType
from app.decimal_utils import (
    D0, D1, to_decimal, quantize_money, quantize_rate, round_lines_then_sum,
    safe_add, safe_sub, safe_mul,
)
from app.models import DiscountTier, TieredDiscount
from app.services.billing_service import compute_line_amounts, _apply_tiered_discount


def test_no_float_allowed():
    with pytest.raises(TypeError):
        to_decimal(1.5)
    with pytest.raises(TypeError):
        to_decimal("0.1") + D("0.2") + 0.3  # last term is float -> TypeError from Decimal
    assert to_decimal("1.5") == D("1.5")
    assert to_decimal(D("1.5")) == D("1.5")
    assert to_decimal(2) == D("2")


def test_quantize_jpy_no_decimals():
    assert quantize_money(D("1234.5"), "JPY") == D("1235")
    assert quantize_money(D("0.004"), "USD") == D("0.00")


def test_discount_then_penalty_order():
    """SLA penalty must apply on (gross - discount), not on gross."""
    r = compute_line_amounts(
        quantity=D("1"), unit_price=D("100"), currency="USD",
        flat_discount_pct=D("10"), sla_penalty_pct=D("10"),
    )
    assert r["gross"] == D("100.00")
    assert r["discount"] == D("10.00")
    # penalty base = 90.00, 10% = 9.00
    assert r["penalty"] == D("9.00")
    assert r["net"] == D("81.00")


def test_equipment_with_pct_discount_and_penalty():
    r = compute_line_amounts(
        quantity=D("10"), unit_price=D("8000"), currency="USD",
        flat_discount_pct=D("5"), sla_penalty_pct=D("2"),
    )
    assert r["gross"] == D("80000.00")
    assert r["discount"] == D("4000.00")
    assert r["penalty"] == D("1520.00")   # (80000-4000)*2%
    assert r["net"] == D("74480.00")


def test_tiered_discount_marginal():
    """STD_VOLUME: 0% on 0..10000, 5% on 10000..50000, 10% on 50000+."""
    tiers = [
        DiscountTier(lower_bound=D("0"), upper_bound=D("10000"), discount_pct=D("0")),
        DiscountTier(lower_bound=D("10000"), upper_bound=D("50000"), discount_pct=D("5")),
        DiscountTier(lower_bound=D("50000"), upper_bound=None, discount_pct=D("10")),
    ]
    # gross 120000 -> (10000*0) + (40000*0.05=2000) + (70000*0.10=7000) = 9000
    assert _apply_tiered_discount(D("120000"), tiers) == D("9000.00")
    # boundary 10000 -> 0
    assert _apply_tiered_discount(D("10000"), tiers) == D("0.00")
    # 50000 exactly -> 40000*0.05 = 2000
    assert _apply_tiered_discount(D("50000"), tiers) == D("2000.00")


def test_tiered_discount_in_compute():
    td = TieredDiscount(name="T", description="")
    td.tiers = [
        DiscountTier(lower_bound=D("0"), upper_bound=D("10000"), discount_pct=D("0")),
        DiscountTier(lower_bound=D("10000"), upper_bound=D("50000"), discount_pct=D("5")),
        DiscountTier(lower_bound=D("50000"), upper_bound=None, discount_pct=D("10")),
    ]
    r = compute_line_amounts(
        quantity=D("1200"), unit_price=D("100"), currency="USD",
        tiered_discount=td, sla_penalty_pct=D("0"),
    )
    assert r["gross"] == D("120000.00")
    assert r["discount"] == D("9000.00")
    assert r["penalty"] == D("0.00")
    assert r["net"] == D("111000.00")


def test_line_by_line_rounding_then_sum_diff():
    """Two lines whose per-line rounded sum differs from the rounded sum of unrounded.

    Each line is 0.005 -> rounds to 0.01. Rounded sum = 0.02.
    Sum of unrounded = 0.010 -> rounds to 0.01.
    Rounding diff = 0.02 - 0.01 = 0.01 recorded separately.
    """
    rounded_sum, rdiff = round_lines_then_sum([D("0.005"), D("0.005")], "USD")
    assert rounded_sum == D("0.02")
    assert rdiff == D("0.01")


def test_safe_arithmetic_rejects_floats():
    with pytest.raises(TypeError):
        safe_add(D("1"), 2.0)
    with pytest.raises(TypeError):
        safe_sub(D("1"), 2.0)
    with pytest.raises(TypeError):
        safe_mul(D("1"), 2.0)
    assert safe_add(D("1.00"), D("2.50")) == D("3.50")
