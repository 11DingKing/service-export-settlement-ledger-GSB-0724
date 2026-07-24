from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.writeoff import WriteOff
from app.schemas.refund_writeoff import WriteOffCreate, WriteOffResponse
from app.services.payment_service import (
    InvalidPaymentStateError,
    PaymentExceedsUnpaidError,
    create_write_off,
    list_write_offs,
)

router = APIRouter(prefix="/api/write-offs", tags=["write-offs"])


@router.post("", response_model=WriteOffResponse, status_code=201)
def create_writeoff_endpoint(data: WriteOffCreate, db: Session = Depends(get_db)):
    try:
        wo = create_write_off(db, data)
        db.commit()
        return wo
    except (InvalidPaymentStateError, PaymentExceedsUnpaidError, ValueError) as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))


@router.get("", response_model=list[WriteOffResponse])
def list_writeoffs_endpoint(
    invoice_id: int | None = None, db: Session = Depends(get_db)
):
    return list_write_offs(db, invoice_id)


@router.get("/{writeoff_id}", response_model=WriteOffResponse)
def get_writeoff_endpoint(writeoff_id: int, db: Session = Depends(get_db)):
    wo = db.get(WriteOff, writeoff_id)
    if not wo:
        raise HTTPException(status_code=404, detail="Write-off not found")
    return wo
