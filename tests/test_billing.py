"""Billing: discount-then-penalty ordering, FX version selection, rounding."""
import datetime as dt
from decimal import Decimal

import pytest

from app.models import Contract, ContractStatus
from app.services.billing import BillLineInput, compute_billing, discount_rate_for


def _contract(db, currency="USD", tiers=None):
    c = Contract(
        code="C-1",
        customer="Cust",
        currency=currency,
        status=ContractStatus.ACTIVE,
        discount_tiers=tiers or [],
    )
    db.add(c)
    db.commit()
    return c


def test_discount_applied_before_penalty(db, seeded_rates):
    # gross 100000 -> 10% tier discount -> 90000, then 10% SLA penalty -> 81000.
    c = _contract(db, "USD", [{"threshold": "50000", "rate": "0.05"},
                              {"threshold": "100000", "rate": "0.10"}])
    result = compute_billing(
        db,
        contract=c,
        invoice_currency="USD",
        business_date=dt.date(2026, 3, 1),
        lines=[BillLineInput("device", "d", Decimal("1"), Decimal("100000"))],
        penalty_rate=Decimal("0.10"),
    )
    assert result.discount_amount == Decimal("10000.00")
    assert result.penalty_amount == Decimal("9000.00")  # 10% of 90000, not of 100000
    assert result.net_amount == Decimal("81000.00")


def test_order_matters_penalty_first_would_differ(db):
    # Prove the two orderings are genuinely different numbers.
    c = _contract(db, "USD", [{"threshold": "0", "rate": "0.20"}])
    result = compute_billing(
        db,
        contract=c,
        invoice_currency="USD",
        business_date=dt.date(2026, 1, 1),
        lines=[BillLineInput("device", "d", Decimal("1"), Decimal("1000"))],
        penalty_rate=Decimal("0.10"),
    )
    # discount-first: 1000 * 0.8 = 800; penalty 10% -> 720
    assert result.net_amount == Decimal("720.00")
    # penalty-first would be 1000*0.9=900 then *0.8 = 720 -- same here by commutativity,
    # so verify the intermediate discount/penalty split reflects discount-first base.
    assert result.discount_amount == Decimal("200.00")
    assert result.penalty_amount == Decimal("80.00")  # 10% of discounted 800


def test_tier_selection_highest_threshold_wins(db):
    c = _contract(db, "USD", [{"threshold": "50000", "rate": "0.05"},
                              {"threshold": "100000", "rate": "0.10"}])
    assert discount_rate_for(c, Decimal("40000")) == Decimal("0")
    assert discount_rate_for(c, Decimal("60000")) == Decimal("0.05")
    assert discount_rate_for(c, Decimal("150000")) == Decimal("0.10")


def test_fx_version_selection_latest_date_then_version(db, seeded_rates):
    # On 2026-06-15, EUR->USD should pick effective 2026-06-01 version 2 (1.25).
    c = _contract(db, "EUR")
    result = compute_billing(
        db,
        contract=c,
        invoice_currency="USD",
        business_date=dt.date(2026, 6, 15),
        lines=[BillLineInput("license", "l", Decimal("1"), Decimal("100"))],
    )
    assert result.fx_version == 2
    assert result.fx_rate == Decimal("1.25")
    assert result.net_amount == Decimal("125.00")


def test_fx_uses_earlier_version_before_new_date(db, seeded_rates):
    c = _contract(db, "EUR")
    result = compute_billing(
        db,
        contract=c,
        invoice_currency="USD",
        business_date=dt.date(2026, 5, 1),
        lines=[BillLineInput("license", "l", Decimal("1"), Decimal("100"))],
    )
    assert result.fx_version == 1
    assert result.fx_rate == Decimal("1.08")


def test_per_line_rounding_then_sum_records_residual(db, seeded_rates):
    # Three lines of 0.335 USD each: per-line round -> 0.34 * 3 = 1.02;
    # exact aggregate 1.005 -> rounds to 1.01. Residual = 0.01.
    c = _contract(db, "USD")
    lines = [BillLineInput("usage", f"u{i}", Decimal("1"), Decimal("0.335")) for i in range(3)]
    result = compute_billing(
        db, contract=c, invoice_currency="USD",
        business_date=dt.date(2026, 1, 1), lines=lines,
    )
    assert result.net_amount == Decimal("1.02")
    assert result.rounding_residual == Decimal("0.01")
