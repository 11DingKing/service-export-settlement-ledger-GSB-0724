"""Payment, refund and write-off (reversal) endpoints."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Payment, Refund, WriteOff
from app.schemas import (
    PaymentCreate,
    PaymentOut,
    PaymentResult,
    RefundCreate,
    RefundOut,
    WriteOffCreate,
    WriteOffOut,
)
from app.services import payment as payment_service
from app.services.fx import RateNotFoundError
from app.services.payment import PaymentError

router = APIRouter(tags=["payments"])


@router.post("/payments", response_model=PaymentResult, status_code=201)
def create_payment(payload: PaymentCreate, db: Session = Depends(get_db)) -> PaymentResult:
    try:
        payment, created = payment_service.record_payment(
            db,
            external_ref=payload.external_ref,
            invoice_id=payload.invoice_id,
            amount=payload.amount,
            currency=payload.currency,
            business_date=payload.business_date,
            is_prepayment=payload.is_prepayment,
            contract_id=payload.contract_id,
        )
    except RateNotFoundError as exc:
        raise HTTPException(422, str(exc))
    except PaymentError as exc:
        raise HTTPException(409, str(exc))
    return PaymentResult(payment=PaymentOut.model_validate(payment), created=created)


@router.get("/payments", response_model=list[PaymentOut])
def list_payments(invoice_id: int | None = None, db: Session = Depends(get_db)) -> list[Payment]:
    stmt = select(Payment)
    if invoice_id is not None:
        stmt = stmt.where(Payment.invoice_id == invoice_id)
    return list(db.execute(stmt).scalars())


@router.post("/refunds", response_model=RefundOut, status_code=201)
def create_refund(payload: RefundCreate, db: Session = Depends(get_db)) -> Refund:
    try:
        return payment_service.refund_payment(
            db,
            payment_id=payload.payment_id,
            amount=payload.amount,
            business_date=payload.business_date,
            reason=payload.reason,
        )
    except PaymentError as exc:
        raise HTTPException(409, str(exc))


@router.get("/refunds", response_model=list[RefundOut])
def list_refunds(db: Session = Depends(get_db)) -> list[Refund]:
    return list(db.execute(select(Refund)).scalars())


@router.post("/write-offs", response_model=WriteOffOut, status_code=201)
def create_write_off(payload: WriteOffCreate, db: Session = Depends(get_db)) -> WriteOff:
    try:
        return payment_service.write_off_invoice(
            db,
            invoice_id=payload.invoice_id,
            amount=payload.amount,
            business_date=payload.business_date,
            reason=payload.reason,
        )
    except PaymentError as exc:
        raise HTTPException(409, str(exc))


@router.get("/write-offs", response_model=list[WriteOffOut])
def list_write_offs(db: Session = Depends(get_db)) -> list[WriteOff]:
    return list(db.execute(select(WriteOff)).scalars())
