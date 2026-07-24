from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.invoice import Invoice, InvoiceStatus
from app.services.decimal_utils import D, round_money, ZERO


def get_ar_aging(db: Session, as_of_date: date | None = None) -> dict[str, Any]:
    if as_of_date is None:
        as_of_date = date.today()

    stmt = select(Invoice).where(
        Invoice.status.in_([
            InvoiceStatus.ISSUED,
            InvoiceStatus.PARTIAL_PAID,
            InvoiceStatus.SETTLED,
        ])
    )
    invoices = list(db.execute(stmt).scalars().all())

    buckets = {
        "current": ZERO,
        "1_30": ZERO,
        "31_60": ZERO,
        "61_90": ZERO,
        "91_plus": ZERO,
    }
    details = []

    for inv in invoices:
        outstanding = round_money(
            D(inv.total_amount)
            - D(inv.paid_amount)
            - D(inv.refunded_amount)
            - D(inv.written_off_amount)
        )
        if outstanding <= ZERO:
            continue

        days_overdue = (as_of_date - inv.due_date).days

        if days_overdue <= 0:
            bucket = "current"
        elif days_overdue <= 30:
            bucket = "1_30"
        elif days_overdue <= 60:
            bucket = "31_60"
        elif days_overdue <= 90:
            bucket = "61_90"
        else:
            bucket = "91_plus"

        buckets[bucket] = round_money(buckets[bucket] + outstanding)
        details.append(
            {
                "invoice_id": inv.id,
                "invoice_number": inv.invoice_number,
                "contract_id": inv.contract_id,
                "invoice_date": str(inv.invoice_date),
                "due_date": str(inv.due_date),
                "currency": inv.currency,
                "total_amount": str(inv.total_amount),
                "outstanding_amount": str(outstanding),
                "days_overdue": max(0, days_overdue),
                "aging_bucket": bucket,
                "status": inv.status.value,
            }
        )

    total = ZERO
    for v in buckets.values():
        total += v

    return {
        "as_of_date": str(as_of_date),
        "buckets": {k: str(v) for k, v in buckets.items()},
        "total_outstanding": str(round_money(total)),
        "invoice_count": len(details),
        "details": details,
    }
