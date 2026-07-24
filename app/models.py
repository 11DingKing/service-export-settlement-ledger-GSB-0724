from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    Date, DateTime, ForeignKey, Integer, Numeric, String, Text, Boolean,
    UniqueConstraint, Index, func, select,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


# ---------------------------------------------------------------------------
# FX (exchange rates, versioned)
# ---------------------------------------------------------------------------
class FxVersion(Base, TimestampMixin):
    __tablename__ = "fx_versions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, unique=True)
    effective_date: Mapped[date] = mapped_column(Date, nullable=False)
    note: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    rates: Mapped[list["FxRate"]] = relationship(back_populates="version", cascade="all, delete-orphan")


class FxRate(Base, TimestampMixin):
    __tablename__ = "fx_rates"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    version_id: Mapped[int] = mapped_column(ForeignKey("fx_versions.id", ondelete="CASCADE"), nullable=False)
    version: Mapped[FxVersion] = relationship(back_populates="rates")
    from_ccy: Mapped[str] = mapped_column(String(3), nullable=False)
    to_ccy: Mapped[str] = mapped_column(String(3), nullable=False)
    rate: Mapped[Decimal] = mapped_column(Numeric(28, 8), nullable=False)  # units of to_ccy per 1 unit of from_ccy
    __table_args__ = (
        UniqueConstraint("version_id", "from_ccy", "to_ccy", name="uq_fx_version_pair"),
        Index("ix_fx_rate_pair_date", "from_ccy", "to_ccy"),
    )


# ---------------------------------------------------------------------------
# Contract & Milestones
# ---------------------------------------------------------------------------
class Contract(Base, TimestampMixin):
    __tablename__ = "contracts"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    contract_no: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    customer_name: Mapped[str] = mapped_column(String(255), nullable=False)
    contract_ccy: Mapped[str] = mapped_column(String(3), nullable=False)
    signed_date: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="DRAFT")
    total_amount: Mapped[Decimal] = mapped_column(Numeric(28, 2), nullable=False, default=Decimal("0"))
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    milestones: Mapped[list["Milestone"]] = relationship(back_populates="contract", cascade="all, delete-orphan")
    charges: Mapped[list["ChargeLine"]] = relationship(back_populates="contract", cascade="all, delete-orphan")
    invoices: Mapped[list["Invoice"]] = relationship(back_populates="contract")


class Milestone(Base, TimestampMixin):
    __tablename__ = "milestones"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    contract_id: Mapped[int] = mapped_column(ForeignKey("contracts.id", ondelete="CASCADE"), nullable=False)
    contract: Mapped[Contract] = relationship(back_populates="milestones")
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    due_date: Mapped[date] = mapped_column(Date, nullable=False)
    completed_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="PLANNED")
    weight_pct: Mapped[Decimal] = mapped_column(Numeric(8, 4), nullable=False, default=Decimal("0"))
    fixed_amount: Mapped[Decimal] = mapped_column(Numeric(28, 2), nullable=False, default=Decimal("0"))


# ---------------------------------------------------------------------------
# Tiered discount definitions
# ---------------------------------------------------------------------------
class TieredDiscount(Base, TimestampMixin):
    __tablename__ = "tiered_discounts"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    tiers: Mapped[list["DiscountTier"]] = relationship(back_populates="discount", cascade="all, delete-orphan", order_by="DiscountTier.lower_bound")


class DiscountTier(Base, TimestampMixin):
    __tablename__ = "discount_tiers"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    discount_id: Mapped[int] = mapped_column(ForeignKey("tiered_discounts.id", ondelete="CASCADE"), nullable=False)
    discount: Mapped[TieredDiscount] = relationship(back_populates="tiers")
    lower_bound: Mapped[Decimal] = mapped_column(Numeric(28, 2), nullable=False)
    upper_bound: Mapped[Decimal | None] = mapped_column(Numeric(28, 2), nullable=True)
    discount_pct: Mapped[Decimal] = mapped_column(Numeric(8, 4), nullable=False)  # percent, e.g. 5.0000 for 5%


# ---------------------------------------------------------------------------
# Charge lines (billing engine output, before invoicing)
# ---------------------------------------------------------------------------
class ChargeLine(Base, TimestampMixin):
    __tablename__ = "charge_lines"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    contract_id: Mapped[int] = mapped_column(ForeignKey("contracts.id", ondelete="CASCADE"), nullable=False)
    contract: Mapped[Contract] = relationship(back_populates="charges")
    milestone_id: Mapped[int | None] = mapped_column(ForeignKey("milestones.id", ondelete="SET NULL"), nullable=True)
    charge_type: Mapped[str] = mapped_column(String(32), nullable=False)
    billing_mode: Mapped[str] = mapped_column(String(32), nullable=False)
    description: Mapped[str] = mapped_column(String(512), default="", nullable=False)
    period_start: Mapped[date | None] = mapped_column(Date, nullable=True)
    period_end: Mapped[date | None] = mapped_column(Date, nullable=True)
    quantity: Mapped[Decimal] = mapped_column(Numeric(28, 4), nullable=False, default=Decimal("0"))
    unit_price: Mapped[Decimal] = mapped_column(Numeric(28, 4), nullable=False, default=Decimal("0"))
    gross_amount: Mapped[Decimal] = mapped_column(Numeric(28, 2), nullable=False, default=Decimal("0"))
    discount_pct: Mapped[Decimal] = mapped_column(Numeric(8, 4), nullable=False, default=Decimal("0"))
    discount_amount: Mapped[Decimal] = mapped_column(Numeric(28, 2), nullable=False, default=Decimal("0"))
    sla_penalty_pct: Mapped[Decimal] = mapped_column(Numeric(8, 4), nullable=False, default=Decimal("0"))
    sla_penalty_amount: Mapped[Decimal] = mapped_column(Numeric(28, 2), nullable=False, default=Decimal("0"))
    net_amount: Mapped[Decimal] = mapped_column(Numeric(28, 2), nullable=False, default=Decimal("0"))
    charge_date: Mapped[date] = mapped_column(Date, nullable=False)
    fx_version_used: Mapped[int | None] = mapped_column(Integer, nullable=True)
    invoiced: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    invoice_line_id: Mapped[int | None] = mapped_column(ForeignKey("invoice_lines.id", ondelete="SET NULL"), nullable=True)


# ---------------------------------------------------------------------------
# Invoice
# ---------------------------------------------------------------------------
class Invoice(Base, TimestampMixin):
    __tablename__ = "invoices"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    invoice_no: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    contract_id: Mapped[int] = mapped_column(ForeignKey("contracts.id", ondelete="RESTRICT"), nullable=False)
    contract: Mapped[Contract] = relationship(back_populates="invoices")
    invoice_ccy: Mapped[str] = mapped_column(String(3), nullable=False)
    issue_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    due_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="DRAFT")
    subtotal: Mapped[Decimal] = mapped_column(Numeric(28, 2), nullable=False, default=Decimal("0"))
    tax_amount: Mapped[Decimal] = mapped_column(Numeric(28, 2), nullable=False, default=Decimal("0"))
    rounding_difference: Mapped[Decimal] = mapped_column(Numeric(28, 2), nullable=False, default=Decimal("0"))
    total_amount: Mapped[Decimal] = mapped_column(Numeric(28, 2), nullable=False, default=Decimal("0"))
    # paid_amount is DERIVED from ledger at query time; we cache it here but re-derive on transitions
    paid_amount: Mapped[Decimal] = mapped_column(Numeric(28, 2), nullable=False, default=Decimal("0"))
    fx_version_used: Mapped[int | None] = mapped_column(Integer, nullable=True)
    memo: Mapped[str] = mapped_column(Text, default="", nullable=False)
    lines: Mapped[list["InvoiceLine"]] = relationship(back_populates="invoice", cascade="all, delete-orphan")

    @property
    def balance(self) -> Decimal:
        return self.total_amount - self.paid_amount


class InvoiceLine(Base, TimestampMixin):
    __tablename__ = "invoice_lines"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    invoice_id: Mapped[int] = mapped_column(ForeignKey("invoices.id", ondelete="CASCADE"), nullable=False)
    invoice: Mapped[Invoice] = relationship(back_populates="lines")
    charge_line_id: Mapped[int | None] = mapped_column(ForeignKey("charge_lines.id", ondelete="SET NULL"), nullable=True)
    charge_type: Mapped[str] = mapped_column(String(32), nullable=False)
    description: Mapped[str] = mapped_column(String(512), default="", nullable=False)
    quantity: Mapped[Decimal] = mapped_column(Numeric(28, 4), nullable=False, default=Decimal("0"))
    unit_price: Mapped[Decimal] = mapped_column(Numeric(28, 4), nullable=False, default=Decimal("0"))
    gross_amount: Mapped[Decimal] = mapped_column(Numeric(28, 2), nullable=False, default=Decimal("0"))
    discount_amount: Mapped[Decimal] = mapped_column(Numeric(28, 2), nullable=False, default=Decimal("0"))
    sla_penalty_amount: Mapped[Decimal] = mapped_column(Numeric(28, 2), nullable=False, default=Decimal("0"))
    net_amount: Mapped[Decimal] = mapped_column(Numeric(28, 2), nullable=False, default=Decimal("0"))
    fx_version_used: Mapped[int | None] = mapped_column(Integer, nullable=True)


# ---------------------------------------------------------------------------
# Payment (with idempotency on external_txn_id)
# ---------------------------------------------------------------------------
class Payment(Base, TimestampMixin):
    __tablename__ = "payments"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    payment_no: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    contract_id: Mapped[int] = mapped_column(ForeignKey("contracts.id", ondelete="RESTRICT"), nullable=False)
    external_txn_id: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    payment_ccy: Mapped[str] = mapped_column(String(3), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(28, 2), nullable=False)
    payment_date: Mapped[date] = mapped_column(Date, nullable=False)
    fx_version_used: Mapped[int | None] = mapped_column(Integer, nullable=True)
    memo: Mapped[str] = mapped_column(Text, default="", nullable=False)
    refunded_amount: Mapped[Decimal] = mapped_column(Numeric(28, 2), nullable=False, default=Decimal("0"))
    allocations: Mapped[list["PaymentAllocation"]] = relationship(back_populates="payment", cascade="all, delete-orphan")


class PaymentAllocation(Base, TimestampMixin):
    __tablename__ = "payment_allocations"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    payment_id: Mapped[int] = mapped_column(ForeignKey("payments.id", ondelete="CASCADE"), nullable=False)
    payment: Mapped[Payment] = relationship(back_populates="allocations")
    invoice_id: Mapped[int] = mapped_column(ForeignKey("invoices.id", ondelete="RESTRICT"), nullable=False)
    invoice: Mapped[Invoice] = relationship()
    amount_payment_ccy: Mapped[Decimal] = mapped_column(Numeric(28, 2), nullable=False)
    amount_invoice_ccy: Mapped[Decimal] = mapped_column(Numeric(28, 2), nullable=False)
    amount_func_ccy: Mapped[Decimal] = mapped_column(Numeric(28, 2), nullable=False, default=Decimal("0"))
    fx_rate_payment_to_invoice: Mapped[Decimal] = mapped_column(Numeric(28, 8), nullable=False)
    fx_rate_invoice_to_func: Mapped[Decimal] = mapped_column(Numeric(28, 8), nullable=False, default=Decimal("1"))
    fx_version_used: Mapped[int | None] = mapped_column(Integer, nullable=True)
    __table_args__ = (
        Index("ix_alloc_invoice", "invoice_id"),
        Index("ix_alloc_payment", "payment_id"),
    )


# ---------------------------------------------------------------------------
# Refund
# ---------------------------------------------------------------------------
class Refund(Base, TimestampMixin):
    __tablename__ = "refunds"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    refund_no: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    payment_id: Mapped[int] = mapped_column(ForeignKey("payments.id", ondelete="RESTRICT"), nullable=False)
    payment: Mapped[Payment] = relationship()
    contract_id: Mapped[int] = mapped_column(ForeignKey("contracts.id", ondelete="RESTRICT"), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(28, 2), nullable=False)  # in payment ccy
    refund_date: Mapped[date] = mapped_column(Date, nullable=False)
    reason: Mapped[str] = mapped_column(Text, default="", nullable=False)
    fx_version_used: Mapped[int | None] = mapped_column(Integer, nullable=True)
    journal_entry_id: Mapped[int | None] = mapped_column(ForeignKey("journal_entries.id", ondelete="SET NULL"), nullable=True)


# ---------------------------------------------------------------------------
# Reversal (write-off / 冲销)
# ---------------------------------------------------------------------------
class Reversal(Base, TimestampMixin):
    __tablename__ = "reversals"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    reversal_no: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    invoice_id: Mapped[int] = mapped_column(ForeignKey("invoices.id", ondelete="RESTRICT"), nullable=False)
    invoice: Mapped[Invoice] = relationship()
    contract_id: Mapped[int] = mapped_column(ForeignKey("contracts.id", ondelete="RESTRICT"), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(28, 2), nullable=False)  # in invoice ccy
    reversal_date: Mapped[date] = mapped_column(Date, nullable=False)
    reason: Mapped[str] = mapped_column(Text, default="", nullable=False)
    fx_version_used: Mapped[int | None] = mapped_column(Integer, nullable=True)
    journal_entry_id: Mapped[int | None] = mapped_column(ForeignKey("journal_entries.id", ondelete="SET NULL"), nullable=True)


# ---------------------------------------------------------------------------
# Immutable double-entry journal
# ---------------------------------------------------------------------------
class JournalEntry(Base, TimestampMixin):
    __tablename__ = "journal_entries"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    entry_no: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    event_type: Mapped[str] = mapped_column(String(32), nullable=False)
    event_id: Mapped[int] = mapped_column(Integer, nullable=False)
    event_date: Mapped[date] = mapped_column(Date, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    contract_id: Mapped[int | None] = mapped_column(ForeignKey("contracts.id", ondelete="SET NULL"), nullable=True)
    memo: Mapped[str] = mapped_column(Text, default="", nullable=False)
    lines: Mapped[list["JournalLine"]] = relationship(back_populates="entry", cascade="all, delete-orphan")


class JournalLine(Base, TimestampMixin):
    __tablename__ = "journal_lines"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    entry_id: Mapped[int] = mapped_column(ForeignKey("journal_entries.id", ondelete="CASCADE"), nullable=False)
    entry: Mapped[JournalEntry] = relationship(back_populates="lines")
    account_code: Mapped[str] = mapped_column(String(8), nullable=False)
    debit_native: Mapped[Decimal] = mapped_column(Numeric(28, 2), nullable=False, default=Decimal("0"))
    credit_native: Mapped[Decimal] = mapped_column(Numeric(28, 2), nullable=False, default=Decimal("0"))
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    debit_func: Mapped[Decimal] = mapped_column(Numeric(28, 2), nullable=False, default=Decimal("0"))
    credit_func: Mapped[Decimal] = mapped_column(Numeric(28, 2), nullable=False, default=Decimal("0"))
    fx_rate: Mapped[Decimal] = mapped_column(Numeric(28, 8), nullable=False, default=Decimal("1"))
    fx_version_used: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Optional reference to the invoice this line contributes to, enabling
    # per-invoice balances to be DERIVED from the ledger rather than mutated.
    invoice_id: Mapped[int | None] = mapped_column(ForeignKey("invoices.id", ondelete="CASCADE"), nullable=True, index=True)
    payment_id: Mapped[int | None] = mapped_column(ForeignKey("payments.id", ondelete="CASCADE"), nullable=True, index=True)
    __table_args__ = (
        Index("ix_jl_account", "account_code"),
        Index("ix_jl_entry", "entry_id"),
    )
