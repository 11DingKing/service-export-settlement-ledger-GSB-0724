from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Optional

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.decimal_utils import (
    D0, D1, to_decimal, quantize_money, safe_mul, safe_sub, safe_add,
)
from app.models import Contract, Milestone, ChargeLine, TieredDiscount, DiscountTier
from app.constants import ChargeType, BillingMode
from app import schemas


PCT = Decimal("100")


def _apply_tiered_discount(gross: Decimal, tiers: list[DiscountTier]) -> Decimal:
    """Marginal volume discount on gross amount. Returns unrounded discount amount."""
    if gross <= D0:
        return D0
    discount = D0
    sorted_tiers = sorted(tiers, key=lambda t: to_decimal(t.lower_bound))
    for t in sorted_tiers:
        lo = to_decimal(t.lower_bound)
        hi = to_decimal(t.upper_bound) if t.upper_bound is not None else None
        if gross <= lo:
            break
        upper = hi if hi is not None else gross
        portion = min(gross, upper) - lo
        if portion <= D0:
            continue
        discount += portion * to_decimal(t.discount_pct) / PCT
    return discount


def compute_line_amounts(
    *,
    quantity: Decimal,
    unit_price: Decimal,
    currency: str,
    flat_discount_pct: Decimal = D0,
    sla_penalty_pct: Decimal = D0,
    tiered_discount: Optional[TieredDiscount] = None,
) -> dict:
    """Pure function: compute gross, discount, penalty, net with line-by-line rounding.

    ORDER: gross -> discount (tiered or flat) -> SLA penalty on (gross - discount) -> net.
    Each amount is rounded to the currency precision PER LINE.
    """
    qty = to_decimal(quantity)
    up = to_decimal(unit_price)
    gross_unrounded = qty * up
    gross = quantize_money(gross_unrounded, currency)

    if tiered_discount is not None and tiered_discount.tiers:
        discount_unrounded = _apply_tiered_discount(gross, tiered_discount.tiers)
    else:
        discount_unrounded = gross * to_decimal(flat_discount_pct) / PCT
    discount_amount = quantize_money(discount_unrounded, currency)

    penalty_base = gross - discount_amount
    penalty_unrounded = penalty_base * to_decimal(sla_penalty_pct) / PCT
    penalty_amount = quantize_money(penalty_unrounded, currency)

    net = quantize_money(gross - discount_amount - penalty_amount, currency)
    return {
        "gross": gross,
        "discount": discount_amount,
        "penalty": penalty_amount,
        "net": net,
    }


def create_charge_line(db: Session, contract_id: int, data: schemas.ChargeLineCreate) -> ChargeLine:
    contract = db.get(Contract, contract_id)
    if contract is None:
        raise HTTPException(404, "Contract not found")
    if contract.status not in {"DRAFT", "ACTIVE"}:
        raise HTTPException(400, f"Cannot add charges to contract in status {contract.status}")
    if data.milestone_id is not None:
        m = db.get(Milestone, data.milestone_id)
        if m is None or m.contract_id != contract_id:
            raise HTTPException(400, "Invalid milestone for contract")

    tiered = None
    if data.tiered_discount_id is not None:
        tiered = db.get(TieredDiscount, data.tiered_discount_id)
        if tiered is None:
            raise HTTPException(404, "Tiered discount not found")

    ccy = contract.contract_ccy
    amts = compute_line_amounts(
        quantity=data.quantity,
        unit_price=data.unit_price,
        currency=ccy,
        flat_discount_pct=data.discount_pct,
        sla_penalty_pct=data.sla_penalty_pct,
        tiered_discount=tiered,
    )

    line = ChargeLine(
        contract_id=contract.id,
        milestone_id=data.milestone_id,
        charge_type=data.charge_type,
        billing_mode=data.billing_mode,
        description=data.description or "",
        period_start=data.period_start,
        period_end=data.period_end,
        quantity=to_decimal(data.quantity),
        unit_price=to_decimal(data.unit_price),
        gross_amount=amts["gross"],
        discount_pct=to_decimal(data.discount_pct),
        discount_amount=amts["discount"],
        sla_penalty_pct=to_decimal(data.sla_penalty_pct),
        sla_penalty_amount=amts["penalty"],
        net_amount=amts["net"],
        charge_date=data.charge_date,
    )
    db.add(line)
    db.flush()
    return line


def get_charge_line(db: Session, line_id: int) -> ChargeLine:
    ln = db.get(ChargeLine, line_id)
    if ln is None:
        raise HTTPException(404, "Charge line not found")
    return ln


def list_charge_lines(db: Session, contract_id: Optional[int] = None, uninvoiced_only: bool = False) -> list[ChargeLine]:
    stmt = select(ChargeLine)
    if contract_id is not None:
        stmt = stmt.where(ChargeLine.contract_id == contract_id)
    if uninvoiced_only:
        stmt = stmt.where(ChargeLine.invoiced.is_(False))
    stmt = stmt.order_by(ChargeLine.charge_date, ChargeLine.id)
    return list(db.scalars(stmt).all())


def create_tiered_discount(db: Session, data: schemas.TieredDiscountCreate) -> TieredDiscount:
    exists = db.scalar(select(TieredDiscount).where(TieredDiscount.name == data.name))
    if exists is not None:
        raise HTTPException(409, f"Tiered discount '{data.name}' already exists")
    td = TieredDiscount(name=data.name, description=data.description or "")
    for t in data.tiers:
        td.tiers.append(DiscountTier(
            lower_bound=to_decimal(t.lower_bound),
            upper_bound=to_decimal(t.upper_bound) if t.upper_bound is not None else None,
            discount_pct=to_decimal(t.discount_pct),
        ))
    db.add(td)
    db.flush()
    return td


def list_tiered_discounts(db: Session) -> list[TieredDiscount]:
    return list(db.scalars(select(TieredDiscount).order_by(TieredDiscount.id)).all())
