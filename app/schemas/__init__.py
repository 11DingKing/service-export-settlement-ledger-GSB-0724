from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Optional, Any

from pydantic import BaseModel, ConfigDict, field_validator

from app.decimal_utils import to_decimal


class AppModel(BaseModel):
    model_config = ConfigDict(from_attributes=True, use_enum_values=True)


class DecimalMixin:
    @field_validator("*", mode="before", check_fields=False)
    @classmethod
    def coerce_decimal(cls, v: Any, info):
        return v


# ----- FX -----
class FxRateIn(AppModel):
    from_ccy: str
    to_ccy: str
    rate: Decimal


class FxVersionCreate(AppModel):
    version: int
    effective_date: date
    note: str = ""
    rates: list[FxRateIn]


class FxRateOut(AppModel):
    from_ccy: str
    to_ccy: str
    rate: Decimal


class FxVersionOut(AppModel):
    id: int
    version: int
    effective_date: date
    note: str
    rates: list[FxRateOut]


# ----- Contract & Milestone -----
class MilestoneCreate(AppModel):
    name: str
    description: str = ""
    due_date: date
    weight_pct: Decimal = Decimal("0")
    fixed_amount: Decimal = Decimal("0")


class MilestoneOut(AppModel):
    id: int
    contract_id: int
    name: str
    description: str
    due_date: date
    completed_date: Optional[date] = None
    status: str
    weight_pct: Decimal
    fixed_amount: Decimal


class ContractCreate(AppModel):
    contract_no: Optional[str] = None
    customer_name: str
    contract_ccy: str
    signed_date: date
    total_amount: Decimal
    description: str = ""
    milestones: list[MilestoneCreate] = []


class ContractUpdate(AppModel):
    status: Optional[str] = None
    description: Optional[str] = None


class ContractOut(AppModel):
    id: int
    contract_no: str
    customer_name: str
    contract_ccy: str
    signed_date: date
    status: str
    total_amount: Decimal
    description: str
    milestones: list[MilestoneOut] = []
    created_at: datetime


class MilestoneComplete(AppModel):
    completed_date: date


# ----- Tiered discount -----
class TierIn(AppModel):
    lower_bound: Decimal
    upper_bound: Optional[Decimal] = None
    discount_pct: Decimal


class TieredDiscountCreate(AppModel):
    name: str
    description: str = ""
    tiers: list[TierIn]


class TierOut(AppModel):
    lower_bound: Decimal
    upper_bound: Optional[Decimal]
    discount_pct: Decimal


class TieredDiscountOut(AppModel):
    id: int
    name: str
    description: str
    tiers: list[TierOut]


# ----- Billing / charge lines -----
class ChargeLineCreate(AppModel):
    milestone_id: Optional[int] = None
    charge_type: str
    billing_mode: str = "FIXED_PREPAYMENT"
    description: str = ""
    period_start: Optional[date] = None
    period_end: Optional[date] = None
    quantity: Decimal = Decimal("0")
    unit_price: Decimal = Decimal("0")
    discount_pct: Decimal = Decimal("0")
    sla_penalty_pct: Decimal = Decimal("0")
    tiered_discount_id: Optional[int] = None
    charge_date: date


class ChargeLineOut(AppModel):
    id: int
    contract_id: int
    milestone_id: Optional[int]
    charge_type: str
    billing_mode: str
    description: str
    quantity: Decimal
    unit_price: Decimal
    gross_amount: Decimal
    discount_pct: Decimal
    discount_amount: Decimal
    sla_penalty_pct: Decimal
    sla_penalty_amount: Decimal
    net_amount: Decimal
    charge_date: date
    fx_version_used: Optional[int]
    invoiced: bool


# ----- Invoice -----
class InvoiceLineOut(AppModel):
    id: int
    charge_type: str
    description: str
    quantity: Decimal
    unit_price: Decimal
    gross_amount: Decimal
    discount_amount: Decimal
    sla_penalty_amount: Decimal
    net_amount: Decimal
    fx_version_used: Optional[int]


class InvoiceCreate(AppModel):
    contract_id: int
    invoice_ccy: str
    issue_date: Optional[date] = None
    due_date: Optional[date] = None
    charge_line_ids: list[int]
    tax_amount: Decimal = Decimal("0")
    memo: str = ""


class InvoiceOut(AppModel):
    id: int
    invoice_no: str
    contract_id: int
    invoice_ccy: str
    issue_date: Optional[date]
    due_date: Optional[date]
    status: str
    subtotal: Decimal
    tax_amount: Decimal
    rounding_difference: Decimal
    total_amount: Decimal
    paid_amount: Decimal
    balance: Decimal
    fx_version_used: Optional[int]
    memo: str
    lines: list[InvoiceLineOut] = []
    created_at: datetime


class InvoiceIssue(AppModel):
    issue_date: date
    due_date: Optional[date] = None


# ----- Payment / allocation -----
class AllocationIn(AppModel):
    invoice_id: int
    amount_invoice_ccy: Optional[Decimal] = None  # if not given, auto (up to outstanding)


class PaymentCreate(AppModel):
    external_txn_id: str
    contract_id: int
    payment_ccy: str
    amount: Decimal
    payment_date: date
    allocations: list[AllocationIn] = []
    memo: str = ""


class AllocationOut(AppModel):
    id: int
    invoice_id: int
    amount_payment_ccy: Decimal
    amount_invoice_ccy: Decimal
    amount_func_ccy: Decimal
    fx_rate_payment_to_invoice: Decimal
    fx_version_used: Optional[int]


class PaymentOut(AppModel):
    id: int
    payment_no: str
    contract_id: int
    external_txn_id: str
    payment_ccy: str
    amount: Decimal
    payment_date: date
    fx_version_used: Optional[int]
    memo: str
    refunded_amount: Decimal
    allocations: list[AllocationOut]


# ----- Refund -----
class RefundCreate(AppModel):
    payment_id: int
    amount: Decimal
    refund_date: date
    reason: str = ""


class RefundOut(AppModel):
    id: int
    refund_no: str
    payment_id: int
    contract_id: int
    amount: Decimal
    refund_date: date
    reason: str
    fx_version_used: Optional[int]


# ----- Reversal -----
class ReversalCreate(AppModel):
    invoice_id: int
    amount: Decimal
    reversal_date: date
    reason: str = ""


class ReversalOut(AppModel):
    id: int
    reversal_no: str
    invoice_id: int
    contract_id: int
    amount: Decimal
    reversal_date: date
    reason: str
    fx_version_used: Optional[int]


# ----- Trial balance / aging -----
class TrialBalanceRow(AppModel):
    account_code: str
    account_name: str
    debit: Decimal
    credit: Decimal
    balance: Decimal


class AgingBucket(AppModel):
    bucket: str
    amount: Decimal
    count: int


class AgingReport(AppModel):
    as_of: date
    currency: str
    total_outstanding: Decimal
    buckets: list[AgingBucket]


# ----- Journal -----
class JournalLineOut(AppModel):
    account_code: str
    account_name: str
    debit_native: Decimal
    credit_native: Decimal
    debit_func: Decimal
    credit_func: Decimal
    currency: str
    invoice_id: Optional[int]
    payment_id: Optional[int]


class JournalEntryOut(AppModel):
    id: int
    entry_no: str
    event_type: str
    event_id: int
    event_date: date
    currency: str
    contract_id: Optional[int]
    memo: str
    lines: list[JournalLineOut]


class Message(AppModel):
    detail: str
