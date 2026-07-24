from datetime import date, datetime
from decimal import Decimal
from typing import Optional

from pydantic import BaseModel, ConfigDict


class RefundCreate(BaseModel):
    payment_id: Optional[int] = None
    invoice_id: int
    refund_date: date
    amount: Decimal
    currency: str
    reason: str


class RefundResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    refund_number: str
    payment_id: Optional[int]
    invoice_id: int
    refund_date: date
    amount: Decimal
    currency: str
    reason: str
    created_at: datetime


class WriteOffCreate(BaseModel):
    invoice_id: int
    writeoff_date: date
    amount: Decimal
    currency: str
    reason: str
    netting_invoice_id: Optional[int] = None


class WriteOffResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    writeoff_number: str
    invoice_id: int
    writeoff_date: date
    amount: Decimal
    currency: str
    reason: str
    netting_invoice_id: Optional[int]
    created_at: datetime
