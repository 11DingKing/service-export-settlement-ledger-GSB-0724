"""Accounts-receivable aging report.

Outstanding balances are computed per invoice from the ledger (never a stored
balance) and bucketed by the age of the invoice's business date relative to a
reference date.
"""
from __future__ import annotations

import datetime as dt
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Invoice, InvoiceStatus
from app.services import ledger
from app.services.money import ZERO, round_money, to_decimal

_BUCKETS = [
    ("current", 0, 30),
    ("31_60", 31, 60),
    ("61_90", 61, 90),
    ("over_90", 91, None),
]


def aging_report(db: Session, as_of: dt.date | None = None) -> dict:
    """Return outstanding receivables bucketed by age, grouped by currency."""
    as_of = as_of or dt.date.today()
    invoices = db.execute(
        select(Invoice).where(
            Invoice.status.in_(
                [InvoiceStatus.ISSUED, InvoiceStatus.PARTIALLY_PAID, InvoiceStatus.SETTLED]
            )
        )
    ).scalars().all()

    per_currency: dict[str, dict] = {}
    details: list[dict] = []

    for inv in invoices:
        outstanding = ledger.invoice_receivable_balance(db, inv)
        if outstanding <= ZERO:
            continue
        age = (as_of - inv.business_date).days
        bucket = _bucket_for(age)
        cur = per_currency.setdefault(
            inv.currency,
            {b[0]: ZERO for b in _BUCKETS} | {"total": ZERO},
        )
        cur[bucket] = round_money(to_decimal(cur[bucket]) + outstanding, inv.currency)
        cur["total"] = round_money(to_decimal(cur["total"]) + outstanding, inv.currency)
        details.append(
            {
                "invoice_id": inv.id,
                "invoice_number": inv.number,
                "currency": inv.currency,
                "business_date": inv.business_date.isoformat(),
                "age_days": age,
                "bucket": bucket,
                "outstanding": outstanding,
            }
        )

    return {
        "as_of": as_of.isoformat(),
        "by_currency": per_currency,
        "invoices": details,
    }


def _bucket_for(age_days: int) -> str:
    for name, lo, hi in _BUCKETS:
        if age_days >= lo and (hi is None or age_days <= hi):
            return name
    return "current"
