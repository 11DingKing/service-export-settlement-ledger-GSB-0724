"""Pydantic request/response schemas.

Monetary fields are typed as :class:`~decimal.Decimal`. Clients send amounts as
JSON strings (e.g. ``"100.00"``) so no float ever touches money. Pydantic parses
strings straight into Decimal; ``model_config`` forbids extras for safety.
"""
from __future__ import annotations

import datetime as dt
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field


class _Base(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ---------------------------------------------------------------- Contracts
class DiscountTier(BaseModel):
    threshold: Decimal
    rate: Decimal


class ContractCreate(BaseModel):
    code: str
    customer: str
    currency: str = Field(min_length=3, max_length=3)
    discount_tiers: list[DiscountTier] = Field(default_factory=list)
    signed_date: dt.date | None = None


class ContractOut(_Base):
    id: int
    code: str
    customer: str
    currency: str
    status: str
    discount_tiers: list[DiscountTier] | None
    signed_date: dt.date | None


# ---------------------------------------------------------------- Milestones
class MilestoneCreate(BaseModel):
    name: str
    sequence: int = 1
    amount: Decimal = Decimal(0)
    sla_penalty_rate: Decimal = Decimal(0)
    due_date: dt.date | None = None


class MilestoneOut(_Base):
    id: int
    contract_id: int
    name: str
    sequence: int
    amount: Decimal
    sla_penalty_rate: Decimal
    status: str
    due_date: dt.date | None


class MilestoneStatusUpdate(BaseModel):
    status: str


# ---------------------------------------------------------------- Exchange rates
class ExchangeRateCreate(BaseModel):
    base_currency: str = Field(min_length=3, max_length=3)
    quote_currency: str = Field(min_length=3, max_length=3)
    rate: Decimal
    effective_date: dt.date
    version: int = 1


class ExchangeRateOut(_Base):
    id: int
    base_currency: str
    quote_currency: str
    rate: Decimal
    effective_date: dt.date
    version: int


# ---------------------------------------------------------------- Usage / billing
class UsageCreate(BaseModel):
    contract_id: int
    milestone_id: int | None = None
    description: str
    quantity: Decimal
    unit_price: Decimal
    usage_date: dt.date


class UsageOut(_Base):
    id: int
    contract_id: int
    milestone_id: int | None
    description: str
    quantity: Decimal
    unit_price: Decimal
    usage_date: dt.date
    billed_invoice_id: int | None


class BillLine(BaseModel):
    line_type: str
    description: str
    quantity: Decimal
    unit_price: Decimal


class BillingPreviewRequest(BaseModel):
    contract_id: int
    invoice_currency: str = Field(min_length=3, max_length=3)
    business_date: dt.date
    lines: list[BillLine]
    penalty_rate: Decimal = Decimal(0)


class ComputedLineOut(BaseModel):
    line_type: str
    description: str
    quantity: Decimal
    unit_price: Decimal
    gross: Decimal
    discount: Decimal
    penalty: Decimal
    net: Decimal


class BillingPreviewOut(BaseModel):
    currency: str
    fx_rate: Decimal
    fx_version: int
    gross_amount: Decimal
    discount_amount: Decimal
    penalty_amount: Decimal
    net_amount: Decimal
    rounding_residual: Decimal
    lines: list[ComputedLineOut]


# ---------------------------------------------------------------- Invoices
class InvoiceCreate(BaseModel):
    contract_id: int
    invoice_currency: str = Field(min_length=3, max_length=3)
    business_date: dt.date
    milestone_id: int | None = None
    penalty_rate: Decimal | None = None
    lines: list[BillLine]
    # If set, consumes unbilled usage records for the contract/milestone as lines.
    include_usage: bool = False


class InvoiceLineOut(_Base):
    id: int
    line_type: str
    description: str
    quantity: Decimal
    unit_price: Decimal
    gross: Decimal
    discount: Decimal
    penalty: Decimal
    net: Decimal


class InvoiceOut(_Base):
    id: int
    number: str | None
    contract_id: int
    milestone_id: int | None
    currency: str
    status: str
    business_date: dt.date
    fx_version: int | None
    fx_rate: Decimal | None
    gross_amount: Decimal
    discount_amount: Decimal
    penalty_amount: Decimal
    net_amount: Decimal
    rounding_residual: Decimal
    outstanding: Decimal | None = None
    paid_amount: Decimal | None = None
    lines: list[InvoiceLineOut] = Field(default_factory=list)


# ---------------------------------------------------------------- Payments
class PaymentCreate(BaseModel):
    external_ref: str
    invoice_id: int | None = None
    contract_id: int | None = None
    amount: Decimal
    currency: str = Field(min_length=3, max_length=3)
    business_date: dt.date
    is_prepayment: bool = False


class PaymentOut(_Base):
    id: int
    external_ref: str
    invoice_id: int | None
    contract_id: int | None
    amount: Decimal
    currency: str
    business_date: dt.date
    fx_version: int | None
    fx_rate: Decimal | None
    applied_amount: Decimal
    applied_currency: str
    status: str
    is_prepayment: bool


class PaymentResult(BaseModel):
    payment: PaymentOut
    created: bool  # False on idempotent replay


# ---------------------------------------------------------------- Refund / write-off
class RefundCreate(BaseModel):
    payment_id: int
    amount: Decimal
    business_date: dt.date
    reason: str = ""


class RefundOut(_Base):
    id: int
    payment_id: int
    invoice_id: int | None
    amount: Decimal
    currency: str
    business_date: dt.date
    reason: str


class WriteOffCreate(BaseModel):
    invoice_id: int
    amount: Decimal | None = None
    business_date: dt.date
    reason: str = ""


class WriteOffOut(_Base):
    id: int
    invoice_id: int
    amount: Decimal
    currency: str
    business_date: dt.date
    reason: str
