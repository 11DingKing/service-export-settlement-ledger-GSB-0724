from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import get_db
from app.schemas.payment import PaymentCreate, PaymentResponse
from app.services.payment_service import (
    DuplicatePaymentError,
    InvalidPaymentStateError,
    PaymentExceedsUnpaidError,
    get_payment,
    list_payments,
    receive_payment,
)

router = APIRouter(prefix="/api/payments", tags=["payments"])


@router.post("", response_model=PaymentResponse, status_code=201)
def receive_payment_endpoint(data: PaymentCreate, db: Session = Depends(get_db)):
    try:
        payment = receive_payment(db, data)
        db.commit()
        return payment
    except DuplicatePaymentError as e:
        db.rollback()
        raise HTTPException(status_code=409, detail=str(e))
    except (InvalidPaymentStateError, PaymentExceedsUnpaidError, ValueError) as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))


@router.get("", response_model=list[PaymentResponse])
def list_payments_endpoint(
    contract_id: int | None = None, db: Session = Depends(get_db)
):
    return list_payments(db, contract_id)


@router.get("/{payment_id}", response_model=PaymentResponse)
def get_payment_endpoint(payment_id: int, db: Session = Depends(get_db)):
    payment = get_payment(db, payment_id)
    if not payment:
        raise HTTPException(status_code=404, detail="Payment not found")
    return payment
