from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Optional

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.decimal_utils import D0, to_decimal, quantize_money
from app.models import Contract, Invoice, Reversal, Payment
from app.constants import InvoiceStatus, AccountCode
from app.services.numbering import next_reversal_no
from app.services.fx_service import rate_for_version
from app.services.ledger_service import create_entry, LineSpec, invoice_outstanding, recompute_invoice_paid
from app import schemas


def _get_invoice(db: Session, invoice_id: int) -> Invoice:
    inv = db.scalar(select(Invoice).where(Invoice.id == invoice_id).with_for_update())
    if inv is None:
        raise HTTPException(404, "Invoice not found")
    return inv


def _get_reversal(db: Session, rid: int) -> Reversal:
    r = db.get(Reversal, rid)
    if r is None:
        raise HTTPException(404, "Reversal not found")
    return r


def list_reversals(db: Session, contract_id: Optional[int] = None) -> list[Reversal]:
    stmt = select(Reversal).order_by(Reversal.id)
    if contract_id is not None:
        stmt = stmt.where(Reversal.contract_id == contract_id)
    return list(db.scalars(stmt).all())


def create_reversal(db: Session, data: schemas.ReversalCreate) -> Reversal:
    inv = _get_invoice(db, data.invoice_id)
    if inv.status not in (InvoiceStatus.ISSUED.value, InvoiceStatus.PARTIAL.value, InvoiceStatus.SETTLED.value):
        raise HTTPException(400, f"Cannot reverse invoice in status {inv.status}")

    contract = db.get(Contract, inv.contract_id)
    if contract is None:
        raise HTTPException(404, "Contract not found")
    func_ccy = contract.contract_ccy.upper()
    inv_ccy = inv.invoice_ccy.upper()

    outstanding = quantize_money(invoice_outstanding(db, inv.id, inv_ccy), inv_ccy)
    if outstanding <= D0:
        raise HTTPException(400, "Invoice has no outstanding balance to reverse")

    amt = quantize_money(to_decimal(data.amount), inv_ccy)
    if amt <= D0:
        raise HTTPException(400, "Reversal amount must be positive")
    if amt > outstanding:
        raise HTTPException(
            400,
            f"Reversal {amt} {inv_ccy} exceeds outstanding {outstanding} {inv_ccy}",
        )

    # Functional amount using the invoice's historical FX version
    rate_if = rate_for_version(db, inv.fx_version_used, inv_ccy, func_ccy)
    amt_func = quantize_money(amt * rate_if, func_ccy)

    reversal = Reversal(
        reversal_no=next_reversal_no(db),
        invoice_id=inv.id,
        contract_id=inv.contract_id,
        amount=amt,
        reversal_date=data.reversal_date,
        reason=data.reason or "",
        fx_version_used=inv.fx_version_used,
    )
    db.add(reversal)
    db.flush()

    lines = [
        LineSpec(
            account=AccountCode.BAD_DEBT,
            debit_native=amt,
            debit_func=amt_func,
            currency=inv_ccy,
            invoice_id=inv.id,
        ),
        LineSpec(
            account=AccountCode.AR,
            credit_native=amt,
            credit_func=amt_func,
            currency=inv_ccy,
            invoice_id=inv.id,
        ),
    ]

    je = create_entry(
        db,
        event_type="REVERSAL",
        event_id=reversal.id,
        event_date=data.reversal_date,
        currency=inv_ccy,
        contract_id=inv.contract_id,
        memo=f"Reversal {reversal.reversal_no} on invoice {inv.invoice_no}",
        lines=lines,
        fx_version=inv.fx_version_used,
    )
    reversal.journal_entry_id = je.id

    # Recompute invoice status (balance derived from ledger)
    paid = recompute_invoice_paid(db, inv)
    inv.paid_amount = paid
    total = to_decimal(inv.total_amount)
    if paid >= total and total > D0:
        inv.status = InvoiceStatus.SETTLED.value
    elif paid > D0:
        inv.status = InvoiceStatus.PARTIAL.value
    else:
        inv.status = InvoiceStatus.ISSUED.value

    db.flush()
    return reversal
