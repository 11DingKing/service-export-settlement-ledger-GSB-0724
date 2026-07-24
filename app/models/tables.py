"""SQLAlchemy table definitions.

Monetary columns use Numeric with generous precision and are always mapped to
Python :class:`~decimal.Decimal`. Amounts are never stored or computed as floats.
"""
from __future__ import annotations

import datetime as dt
from decimal import Decimal

from sqlalchemy import (
    JSON,
    CheckConstraint,
    Date,
    DateTime,
    Enum,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base
from app.models.enums import (
    Account,
    ContractStatus,
    InvoiceStatus,
    JournalEntryType,
    LineType,
    MilestoneStatus,
    PaymentStatus,
)
from app.models.types import MoneyType, RateType

# Precision wide enough for qty*price*rate before deliberate quantization.
# On Postgres these are NUMERIC; on SQLite (tests) they persist as exact text.


def Money():
    return MoneyType()


def Rate():
    return RateType()


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


class Contract(Base):
    __tablename__ = "contracts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    customer: Mapped[str] = mapped_column(String(255))
    currency: Mapped[str] = mapped_column(String(3))
    status: Mapped[ContractStatus] = mapped_column(
        Enum(ContractStatus, name="contract_status"), default=ContractStatus.DRAFT
    )
    # Tiered discount schedule: list of {"threshold": "10000", "rate": "0.05"}.
    # Applied to the pre-discount gross; highest matched threshold wins.
    discount_tiers: Mapped[list | None] = mapped_column(JSON, default=list)
    signed_date: Mapped[dt.date | None] = mapped_column(Date, nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=_now)

    milestones: Mapped[list["Milestone"]] = relationship(back_populates="contract", cascade="all, delete-orphan")
    invoices: Mapped[list["Invoice"]] = relationship(back_populates="contract")


class Milestone(Base):
    __tablename__ = "milestones"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    contract_id: Mapped[int] = mapped_column(ForeignKey("contracts.id"), index=True)
    name: Mapped[str] = mapped_column(String(255))
    sequence: Mapped[int] = mapped_column(Integer, default=1)
    # Planned amount in the contract currency.
    amount: Mapped[Decimal] = mapped_column(Money(), default=Decimal(0))
    # SLA penalty rate applied after discount, e.g. "0.10" for 10%.
    sla_penalty_rate: Mapped[Decimal] = mapped_column(Money(), default=Decimal(0))
    status: Mapped[MilestoneStatus] = mapped_column(
        Enum(MilestoneStatus, name="milestone_status"), default=MilestoneStatus.PENDING
    )
    due_date: Mapped[dt.date | None] = mapped_column(Date, nullable=True)

    contract: Mapped["Contract"] = relationship(back_populates="milestones")


class ExchangeRate(Base):
    """Maintained FX rates. Selection picks the latest effective_date <= business
    date for a (base, quote) pair; the chosen row's ``version`` is recorded on
    every document that uses it."""

    __tablename__ = "exchange_rates"
    __table_args__ = (
        UniqueConstraint("base_currency", "quote_currency", "effective_date", "version",
                         name="uq_rate_pair_date_version"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    base_currency: Mapped[str] = mapped_column(String(3), index=True)
    quote_currency: Mapped[str] = mapped_column(String(3), index=True)
    # 1 base = rate quote.
    rate: Mapped[Decimal] = mapped_column(Rate())
    effective_date: Mapped[dt.date] = mapped_column(Date, index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=_now)


class UsageRecord(Base):
    """Metered usage feeding usage-based billing."""

    __tablename__ = "usage_records"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    contract_id: Mapped[int] = mapped_column(ForeignKey("contracts.id"), index=True)
    milestone_id: Mapped[int | None] = mapped_column(ForeignKey("milestones.id"), nullable=True)
    description: Mapped[str] = mapped_column(String(255))
    quantity: Mapped[Decimal] = mapped_column(Money())
    unit_price: Mapped[Decimal] = mapped_column(Money())  # in contract currency
    usage_date: Mapped[dt.date] = mapped_column(Date)
    billed_invoice_id: Mapped[int | None] = mapped_column(ForeignKey("invoices.id"), nullable=True)


class Invoice(Base):
    __tablename__ = "invoices"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    number: Mapped[str | None] = mapped_column(String(64), unique=True, nullable=True)
    contract_id: Mapped[int] = mapped_column(ForeignKey("contracts.id"), index=True)
    milestone_id: Mapped[int | None] = mapped_column(ForeignKey("milestones.id"), nullable=True)
    currency: Mapped[str] = mapped_column(String(3))  # invoice currency
    status: Mapped[InvoiceStatus] = mapped_column(
        Enum(InvoiceStatus, name="invoice_status"), default=InvoiceStatus.DRAFT
    )
    business_date: Mapped[dt.date] = mapped_column(Date)
    # FX version used to convert contract currency -> invoice currency (nullable if same ccy).
    fx_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    fx_rate: Mapped[Decimal | None] = mapped_column(Rate(), nullable=True)

    # Aggregated, rounded amounts in invoice currency (derived, stored for reporting).
    gross_amount: Mapped[Decimal] = mapped_column(Money(), default=Decimal(0))
    discount_amount: Mapped[Decimal] = mapped_column(Money(), default=Decimal(0))
    penalty_amount: Mapped[Decimal] = mapped_column(Money(), default=Decimal(0))
    net_amount: Mapped[Decimal] = mapped_column(Money(), default=Decimal(0))
    rounding_residual: Mapped[Decimal] = mapped_column(Money(), default=Decimal(0))

    issued_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=_now)

    contract: Mapped["Contract"] = relationship(back_populates="invoices")
    lines: Mapped[list["InvoiceLine"]] = relationship(back_populates="invoice", cascade="all, delete-orphan")


class InvoiceLine(Base):
    __tablename__ = "invoice_lines"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    invoice_id: Mapped[int] = mapped_column(ForeignKey("invoices.id"), index=True)
    line_type: Mapped[LineType] = mapped_column(Enum(LineType, name="line_type"))
    description: Mapped[str] = mapped_column(String(255))
    quantity: Mapped[Decimal] = mapped_column(Money())
    unit_price: Mapped[Decimal] = mapped_column(Money())  # in contract currency

    # Computed in invoice currency (per-line rounded).
    amount_unrounded: Mapped[Decimal] = mapped_column(Money(), default=Decimal(0))
    gross: Mapped[Decimal] = mapped_column(Money(), default=Decimal(0))
    discount: Mapped[Decimal] = mapped_column(Money(), default=Decimal(0))
    penalty: Mapped[Decimal] = mapped_column(Money(), default=Decimal(0))
    net: Mapped[Decimal] = mapped_column(Money(), default=Decimal(0))

    invoice: Mapped["Invoice"] = relationship(back_populates="lines")


class JournalEntry(Base):
    """Immutable accounting entry. Never updated or deleted after creation."""

    __tablename__ = "journal_entries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    entry_type: Mapped[JournalEntryType] = mapped_column(Enum(JournalEntryType, name="journal_entry_type"))
    currency: Mapped[str] = mapped_column(String(3))
    business_date: Mapped[dt.date] = mapped_column(Date)
    memo: Mapped[str] = mapped_column(Text, default="")
    # Soft links to originating documents (for aggregation, not mutation).
    contract_id: Mapped[int | None] = mapped_column(ForeignKey("contracts.id"), nullable=True)
    invoice_id: Mapped[int | None] = mapped_column(ForeignKey("invoices.id"), nullable=True, index=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=_now)

    lines: Mapped[list["JournalLine"]] = relationship(back_populates="entry", cascade="all, delete-orphan")


class JournalLine(Base):
    __tablename__ = "journal_lines"
    __table_args__ = (
        CheckConstraint("debit >= 0 AND credit >= 0", name="ck_line_non_negative"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    entry_id: Mapped[int] = mapped_column(ForeignKey("journal_entries.id"), index=True)
    account: Mapped[Account] = mapped_column(Enum(Account, name="account"))
    debit: Mapped[Decimal] = mapped_column(Money(), default=Decimal(0))
    credit: Mapped[Decimal] = mapped_column(Money(), default=Decimal(0))
    currency: Mapped[str] = mapped_column(String(3))
    invoice_id: Mapped[int | None] = mapped_column(ForeignKey("invoices.id"), nullable=True, index=True)

    entry: Mapped["JournalEntry"] = relationship(back_populates="lines")


class Payment(Base):
    __tablename__ = "payments"
    __table_args__ = (
        UniqueConstraint("external_ref", name="uq_payment_external_ref"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # Idempotency key: the external processor's transaction id.
    external_ref: Mapped[str] = mapped_column(String(128), index=True)
    invoice_id: Mapped[int | None] = mapped_column(ForeignKey("invoices.id"), nullable=True, index=True)
    contract_id: Mapped[int | None] = mapped_column(ForeignKey("contracts.id"), nullable=True)

    amount: Mapped[Decimal] = mapped_column(Money())  # in payment currency
    currency: Mapped[str] = mapped_column(String(3))  # payment currency
    business_date: Mapped[dt.date] = mapped_column(Date)

    fx_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    fx_rate: Mapped[Decimal | None] = mapped_column(Rate(), nullable=True)
    applied_amount: Mapped[Decimal] = mapped_column(Money())  # in invoice/contract currency
    applied_currency: Mapped[str] = mapped_column(String(3))

    status: Mapped[PaymentStatus] = mapped_column(
        Enum(PaymentStatus, name="payment_status"), default=PaymentStatus.APPLIED
    )
    is_prepayment: Mapped[bool] = mapped_column(default=False)
    entry_id: Mapped[int | None] = mapped_column(ForeignKey("journal_entries.id"), nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=_now)


class Refund(Base):
    __tablename__ = "refunds"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    payment_id: Mapped[int] = mapped_column(ForeignKey("payments.id"), index=True)
    invoice_id: Mapped[int | None] = mapped_column(ForeignKey("invoices.id"), nullable=True)
    amount: Mapped[Decimal] = mapped_column(Money())  # in applied (invoice) currency
    currency: Mapped[str] = mapped_column(String(3))
    business_date: Mapped[dt.date] = mapped_column(Date)
    reason: Mapped[str] = mapped_column(String(255), default="")
    entry_id: Mapped[int | None] = mapped_column(ForeignKey("journal_entries.id"), nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=_now)


class WriteOff(Base):
    """Reversal (冲销) of an invoice's outstanding receivable via a mirror entry."""

    __tablename__ = "write_offs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    invoice_id: Mapped[int] = mapped_column(ForeignKey("invoices.id"), index=True)
    amount: Mapped[Decimal] = mapped_column(Money())  # in invoice currency
    currency: Mapped[str] = mapped_column(String(3))
    business_date: Mapped[dt.date] = mapped_column(Date)
    reason: Mapped[str] = mapped_column(String(255), default="")
    entry_id: Mapped[int | None] = mapped_column(ForeignKey("journal_entries.id"), nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=_now)
