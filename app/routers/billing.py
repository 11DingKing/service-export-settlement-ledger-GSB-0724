"""Exchange rate maintenance and billing preview endpoints."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Contract, ExchangeRate, UsageRecord
from app.schemas import (
    BillingPreviewOut,
    BillingPreviewRequest,
    ComputedLineOut,
    ExchangeRateCreate,
    ExchangeRateOut,
    UsageCreate,
    UsageOut,
)
from app.services.billing import BillLineInput, compute_billing
from app.services.fx import RateNotFoundError

router = APIRouter(tags=["billing"])


@router.post("/exchange-rates", response_model=ExchangeRateOut, status_code=201)
def create_rate(payload: ExchangeRateCreate, db: Session = Depends(get_db)) -> ExchangeRate:
    rate = ExchangeRate(
        base_currency=payload.base_currency.upper(),
        quote_currency=payload.quote_currency.upper(),
        rate=payload.rate,
        effective_date=payload.effective_date,
        version=payload.version,
    )
    db.add(rate)
    db.flush()
    return rate


@router.get("/exchange-rates", response_model=list[ExchangeRateOut])
def list_rates(db: Session = Depends(get_db)) -> list[ExchangeRate]:
    return list(
        db.execute(
            select(ExchangeRate).order_by(
                ExchangeRate.base_currency,
                ExchangeRate.quote_currency,
                ExchangeRate.effective_date,
                ExchangeRate.version,
            )
        ).scalars()
    )


@router.post("/usage", response_model=UsageOut, status_code=201)
def create_usage(payload: UsageCreate, db: Session = Depends(get_db)) -> UsageRecord:
    if db.get(Contract, payload.contract_id) is None:
        raise HTTPException(404, "contract not found")
    usage = UsageRecord(
        contract_id=payload.contract_id,
        milestone_id=payload.milestone_id,
        description=payload.description,
        quantity=payload.quantity,
        unit_price=payload.unit_price,
        usage_date=payload.usage_date,
    )
    db.add(usage)
    db.flush()
    return usage


@router.get("/usage", response_model=list[UsageOut])
def list_usage(contract_id: int | None = None, db: Session = Depends(get_db)) -> list[UsageRecord]:
    stmt = select(UsageRecord)
    if contract_id is not None:
        stmt = stmt.where(UsageRecord.contract_id == contract_id)
    return list(db.execute(stmt).scalars())


@router.post("/billing/preview", response_model=BillingPreviewOut)
def preview_billing(payload: BillingPreviewRequest, db: Session = Depends(get_db)) -> BillingPreviewOut:
    contract = db.get(Contract, payload.contract_id)
    if contract is None:
        raise HTTPException(404, "contract not found")
    try:
        result = compute_billing(
            db,
            contract=contract,
            invoice_currency=payload.invoice_currency,
            business_date=payload.business_date,
            lines=[
                BillLineInput(
                    line_type=l.line_type,
                    description=l.description,
                    quantity=l.quantity,
                    unit_price=l.unit_price,
                )
                for l in payload.lines
            ],
            penalty_rate=payload.penalty_rate,
        )
    except RateNotFoundError as exc:
        raise HTTPException(422, str(exc))
    return BillingPreviewOut(
        currency=result.currency,
        fx_rate=result.fx_rate,
        fx_version=result.fx_version,
        gross_amount=result.gross_amount,
        discount_amount=result.discount_amount,
        penalty_amount=result.penalty_amount,
        net_amount=result.net_amount,
        rounding_residual=result.rounding_residual,
        lines=[
            ComputedLineOut(
                line_type=cl.line_type,
                description=cl.description,
                quantity=cl.quantity,
                unit_price=cl.unit_price,
                gross=cl.gross,
                discount=cl.discount,
                penalty=cl.penalty,
                net=cl.net,
            )
            for cl in result.lines
        ],
    )
