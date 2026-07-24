from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.decimal_utils import D0, to_decimal, quantize_money
from app.models import Invoice
from app.constants import InvoiceStatus
from app.services.ledger_service import invoice_outstanding
from app.services.fx_service import resolve_rate


BUCKETS = [
    ("current", 0, 0),
    ("1_30", 1, 30),
    ("31_60", 31, 60),
    ("61_90", 61, 90),
    ("over_90", 91, None),
]


def aging_report(db: Session, as_of: date, currency: str = "USD", contract_id: Optional[int] = None) -> dict:
    currency = currency.upper()
    stmt = select(Invoice).where(
        Invoice.status.in_([
            InvoiceStatus.ISSUED.value,
            InvoiceStatus.PARTIAL.value,
            InvoiceStatus.SETTLED.value,
        ])
    )
    if contract_id is not None:
        stmt = stmt.where(Invoice.contract_id == contract_id)
    invoices = db.scalars(stmt).all()

    totals = {b[0]: D0 for b in BUCKETS}
    counts = {b[0]: 0 for b in BUCKETS}
    grand_total = D0

    for inv in invoices:
        inv_ccy = inv.invoice_ccy.upper()
        outstanding = quantize_money(invoice_outstanding(db, inv.id, inv_ccy), inv_ccy)
        if outstanding <= D0:
            continue
        # age by due date
        due = inv.due_date or inv.issue_date
        if due is None:
            continue
        days = (as_of - due).days
        if days < 0:
            bucket = "current"
        else:
            for name, lo, hi in BUCKETS:
                if name == "current":
                    continue
                if hi is None and days >= lo:
                    bucket = name
                    break
                if lo <= days <= hi:
                    bucket = name
                    break
            else:
                bucket = "over_90"
        # convert outstanding to reporting currency
        inv_ccy = inv.invoice_ccy.upper()
        if inv_ccy == currency:
            amt = quantize_money(outstanding, currency)
        else:
            rate, _ = resolve_rate(db, inv_ccy, currency, as_of)
            amt = quantize_money(outstanding * rate, currency)
        totals[bucket] += amt
        counts[bucket] += 1
        grand_total += amt

    return {
        "as_of": as_of,
        "currency": currency,
        "total_outstanding": quantize_money(grand_total, currency),
        "buckets": [
            {"bucket": name, "amount": quantize_money(totals[name], currency), "count": counts[name]}
            for name, _, _ in BUCKETS
        ],
    }
