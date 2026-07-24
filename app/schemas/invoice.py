from datetime import date, datetime
from decimal import Decimal
from typing import Optional

from pydantic import BaseModel, ConfigDict

from app.models.invoice import InvoiceStatus


class InvoiceLineCreate(BaseModel):
    description: str
    line_type: str
    quantity: Decimal
    unit_price: Decimal
    reference_type: Optional[str] = None
    reference_id: Optional[int] = None
    sort_order: int = 0


class InvoiceLineResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    description: str
    line_type: str
    quantity: Decimal
    unit_price: Decimal
    line_amount: Decimal
    discount_amount: Decimal
    penalty_amount: Decimal
    net_amount: Decimal
    reference_type: Optional[str]
    reference_id: Optional[int]
    sort_order: int


class InvoiceCreateFromMilestone(BaseModel):
    milestone_ids: list[int]
    invoice_date: date
    due_date: date
    currency: str
    sla_metrics: Optional[dict[str, Decimal]] = None
    notes: Optional[str] = None


class InvoiceCreateFromUsage(BaseModel):
    usage_record_ids: list[int]
    invoice_date: date
    due_date: date
    currency: str
    sla_metrics: Optional[dict[str, Decimal]] = None
    notes: Optional[str] = None


class InvoiceCreateCustom(BaseModel):
    contract_id: int
    invoice_date: date
    due_date: date
    currency: str
    lines: list[InvoiceLineCreate]
    sla_metrics: Optional[dict[str, Decimal]] = None
    notes: Optional[str] = None


class InvoiceStatusUpdate(BaseModel):
    status: InvoiceStatus


class InvoiceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    invoice_number: str
    contract_id: int
    invoice_date: date
    due_date: date
    currency: str
    contract_currency: str
    status: InvoiceStatus
    subtotal: Decimal
    discount_amount: Decimal
    penalty_amount: Decimal
    total_amount: Decimal
    paid_amount: Decimal
    refunded_amount: Decimal
    written_off_amount: Decimal
    rounding_difference: Decimal
    exchange_rate: Optional[Decimal]
    exchange_rate_version: Optional[int]
    notes: Optional[str]
    created_at: datetime
    lines: list[InvoiceLineResponse] = []
