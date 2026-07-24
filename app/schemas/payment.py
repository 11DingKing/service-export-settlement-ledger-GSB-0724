from datetime import date, datetime
from decimal import Decimal
from typing import Optional

from pydantic import BaseModel, ConfigDict


class PaymentCreate(BaseModel):
    external_transaction_id: str
    contract_id: int
    payment_date: date
    currency: str
    amount: Decimal
    payer: str
    invoice_ids: list[int] = []
    notes: Optional[str] = None


class PaymentApplicationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    payment_id: int
    invoice_id: int
    amount_applied: Decimal


class PaymentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    payment_number: str
    external_transaction_id: str
    contract_id: int
    payment_date: date
    currency: str
    amount: Decimal
    exchange_rate: Optional[Decimal]
    exchange_rate_version: Optional[int]
    payer: str
    notes: Optional[str]
    created_at: datetime
    applications: list[PaymentApplicationResponse] = []
