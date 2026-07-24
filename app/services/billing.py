"""Billing computation: tiered discounts, SLA penalties, FX and rounding.

Ordering rule (exercised by tests): the tiered **discount** is applied to the
gross first, then the **SLA penalty** is applied to the already-discounted base.

Rounding rule: each line is converted to the invoice currency and rounded
independently, then the rounded lines are summed. The residual between that sum
and the rounded conversion of the exact aggregate is recorded separately (and
posted to an FX/rounding account so the journal entry still balances).
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from decimal import Decimal

from sqlalchemy.orm import Session

from app.models import Contract
from app.services.fx import resolve_rate
from app.services.money import ZERO, round_money, to_decimal


@dataclass
class BillLineInput:
    line_type: str
    description: str
    quantity: Decimal
    unit_price: Decimal  # contract currency


@dataclass
class ComputedLine:
    line_type: str
    description: str
    quantity: Decimal
    unit_price: Decimal
    amount_unrounded: Decimal  # invoice ccy, pre-rounding gross
    gross: Decimal
    discount: Decimal
    penalty: Decimal
    net: Decimal


@dataclass
class BillingResult:
    currency: str
    fx_rate: Decimal
    fx_version: int
    gross_amount: Decimal
    discount_amount: Decimal
    penalty_amount: Decimal
    net_amount: Decimal
    rounding_residual: Decimal
    lines: list[ComputedLine] = field(default_factory=list)


def discount_rate_for(contract: Contract, gross_contract_ccy: Decimal) -> Decimal:
    """Pick the tiered discount rate: highest threshold that gross meets/exceeds."""
    tiers = contract.discount_tiers or []
    best = ZERO
    best_threshold: Decimal | None = None
    for tier in tiers:
        threshold = to_decimal(tier["threshold"])
        rate = to_decimal(tier["rate"])
        if gross_contract_ccy >= threshold and (best_threshold is None or threshold > best_threshold):
            best = rate
            best_threshold = threshold
    return best


def compute_billing(
    db: Session,
    *,
    contract: Contract,
    invoice_currency: str,
    business_date: dt.date,
    lines: list[BillLineInput],
    penalty_rate: Decimal = ZERO,
) -> BillingResult:
    """Compute a fully-priced invoice in the invoice currency.

    ``penalty_rate`` is the SLA penalty (e.g. Decimal("0.10")) applied to the
    discounted base of every line.
    """
    invoice_currency = invoice_currency.upper()
    penalty_rate = to_decimal(penalty_rate)

    resolved = resolve_rate(db, contract.currency, invoice_currency, business_date)
    rate = resolved.rate

    # Tier is decided on the pre-discount gross in the contract currency.
    gross_contract = sum((to_decimal(l.quantity) * to_decimal(l.unit_price) for l in lines), ZERO)
    disc_rate = discount_rate_for(contract, gross_contract)

    computed: list[ComputedLine] = []
    sum_gross = ZERO
    sum_discount = ZERO
    sum_penalty = ZERO
    sum_net = ZERO
    # Exact (unrounded) net in invoice ccy for residual computation.
    exact_net = ZERO

    for l in lines:
        qty = to_decimal(l.quantity)
        price = to_decimal(l.unit_price)
        line_gross_c = qty * price
        line_discount_c = line_gross_c * disc_rate
        discounted_base_c = line_gross_c - line_discount_c
        line_penalty_c = discounted_base_c * penalty_rate
        line_net_c = discounted_base_c - line_penalty_c

        # Convert to invoice currency and round each component per line.
        gross = round_money(line_gross_c * rate, invoice_currency)
        discount = round_money(line_discount_c * rate, invoice_currency)
        penalty = round_money(line_penalty_c * rate, invoice_currency)
        net = round_money(gross - discount - penalty, invoice_currency)
        amount_unrounded = line_gross_c * rate

        computed.append(
            ComputedLine(
                line_type=l.line_type,
                description=l.description,
                quantity=qty,
                unit_price=price,
                amount_unrounded=amount_unrounded,
                gross=gross,
                discount=discount,
                penalty=penalty,
                net=net,
            )
        )
        sum_gross += gross
        sum_discount += discount
        sum_penalty += penalty
        sum_net += net
        exact_net += line_net_c * rate

    net_amount = round_money(sum_net, invoice_currency)
    # Residual = per-line-rounded sum minus the rounded exact aggregate.
    rounding_residual = round_money(net_amount - round_money(exact_net, invoice_currency), invoice_currency)

    return BillingResult(
        currency=invoice_currency,
        fx_rate=rate,
        fx_version=resolved.version,
        gross_amount=round_money(sum_gross, invoice_currency),
        discount_amount=round_money(sum_discount, invoice_currency),
        penalty_amount=round_money(sum_penalty, invoice_currency),
        net_amount=net_amount,
        rounding_residual=rounding_residual,
        lines=computed,
    )
