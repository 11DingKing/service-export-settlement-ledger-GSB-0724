from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.refund import Refund
from app.schemas.refund_writeoff import RefundCreate, RefundResponse
from app.services.payment_service import (
    InvalidPaymentStateError,
    PaymentExceedsUnpaidError,
    create_refund,
    list_refunds,
)

router = APIRouter(prefix="/api/refunds", tags=["refunds"])


@router.post("", response_model=RefundResponse, status_code=201)
def create_refund_endpoint(data: RefundCreate, db: Session = Depends(get_db)):
    try:
        refund = create_refund(db, data)
        db.commit()
        return refund
    except (InvalidPaymentStateError, PaymentExceedsUnpaidError, ValueError) as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))


@router.get("", response_model=list[RefundResponse])
def list_refunds_endpoint(
    invoice_id: int | None = None, db: Session = Depends(get_db)
):
    return list_refunds(db, invoice_id)


@router.get("/{refund_id}", response_model=RefundResponse)
def get_refund_endpoint(refund_id: int, db: Session = Depends(get_db)):
    refund = db.get(Refund, refund_id)
    if not refund:
        raise HTTPException(status_code=404, detail="Refund not found")
    return refund
