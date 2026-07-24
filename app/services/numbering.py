from __future__ import annotations

from sqlalchemy import select, func
from sqlalchemy.orm import Session

from app.models import (
    Contract, Milestone, Invoice, InvoiceLine, Payment, PaymentAllocation,
    Refund, Reversal, ChargeLine,
)


def next_contract_no(db: Session) -> str:
    n = (db.scalar(select(func.coalesce(func.max(Contract.id), 0))) or 0) + 1
    return f"CT-{n:08d}"


def next_invoice_no(db: Session) -> str:
    n = (db.scalar(select(func.coalesce(func.max(Invoice.id), 0))) or 0) + 1
    return f"INV-{n:08d}"


def next_payment_no(db: Session) -> str:
    n = (db.scalar(select(func.coalesce(func.max(Payment.id), 0))) or 0) + 1
    return f"PAY-{n:08d}"


def next_refund_no(db: Session) -> str:
    n = (db.scalar(select(func.coalesce(func.max(Refund.id), 0))) or 0) + 1
    return f"REF-{n:08d}"


def next_reversal_no(db: Session) -> str:
    n = (db.scalar(select(func.coalesce(func.max(Reversal.id), 0))) or 0) + 1
    return f"REV-{n:08d}"
