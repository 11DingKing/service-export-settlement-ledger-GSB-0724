"""Invoice endpoints: create draft, issue, void, get, list."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Contract, Invoice, UsageRecord
from app.schemas import InvoiceCreate, InvoiceOut
from app.services import invoice as invoice_service
from app.services import ledger
from app.services.billing import BillLineInput
from app.services.fx import RateNotFoundError
from app.services.invoice import InvoiceStateError
from app.services.money import to_decimal

router = APIRouter(prefix="/invoices", tags=["invoices"])


def _serialize(db: Session, invoice: Invoice) -> InvoiceOut:
    out = InvoiceOut.model_validate(invoice)
    out.outstanding = ledger.invoice_receivable_balance(db, invoice)
    out.paid_amount = ledger.invoice_paid_amount(db, invoice)
    return out


@router.post("", response_model=InvoiceOut, status_code=201)
def create_invoice(payload: InvoiceCreate, db: Session = Depends(get_db)) -> InvoiceOut:
    contract = db.get(Contract, payload.contract_id)
    if contract is None:
        raise HTTPException(404, "contract not found")

    lines = [
        BillLineInput(
            line_type=l.line_type,
            description=l.description,
            quantity=l.quantity,
            unit_price=l.unit_price,
        )
        for l in payload.lines
    ]

    consumed: list[UsageRecord] = []
    if payload.include_usage:
        stmt = select(UsageRecord).where(
            UsageRecord.contract_id == payload.contract_id,
            UsageRecord.billed_invoice_id.is_(None),
        )
        if payload.milestone_id is not None:
            stmt = stmt.where(UsageRecord.milestone_id == payload.milestone_id)
        for u in db.execute(stmt).scalars():
            lines.append(
                BillLineInput(
                    line_type="usage",
                    description=u.description,
                    quantity=to_decimal(u.quantity),
                    unit_price=to_decimal(u.unit_price),
                )
            )
            consumed.append(u)

    if not lines:
        raise HTTPException(422, "invoice must have at least one line")

    try:
        invoice = invoice_service.create_draft(
            db,
            contract=contract,
            invoice_currency=payload.invoice_currency,
            business_date=payload.business_date,
            lines=lines,
            milestone_id=payload.milestone_id,
            penalty_rate=payload.penalty_rate,
        )
    except RateNotFoundError as exc:
        raise HTTPException(422, str(exc))

    for u in consumed:
        u.billed_invoice_id = invoice.id
    db.flush()
    return _serialize(db, invoice)


@router.post("/{invoice_id}/issue", response_model=InvoiceOut)
def issue_invoice(invoice_id: int, db: Session = Depends(get_db)) -> InvoiceOut:
    invoice = db.get(Invoice, invoice_id)
    if invoice is None:
        raise HTTPException(404, "invoice not found")
    try:
        invoice_service.issue(db, invoice)
    except InvoiceStateError as exc:
        raise HTTPException(409, str(exc))
    return _serialize(db, invoice)


@router.post("/{invoice_id}/void", response_model=InvoiceOut)
def void_invoice(invoice_id: int, db: Session = Depends(get_db)) -> InvoiceOut:
    invoice = db.get(Invoice, invoice_id)
    if invoice is None:
        raise HTTPException(404, "invoice not found")
    try:
        invoice_service.void(db, invoice)
    except InvoiceStateError as exc:
        raise HTTPException(409, str(exc))
    return _serialize(db, invoice)


@router.get("/{invoice_id}", response_model=InvoiceOut)
def get_invoice(invoice_id: int, db: Session = Depends(get_db)) -> InvoiceOut:
    invoice = db.get(Invoice, invoice_id)
    if invoice is None:
        raise HTTPException(404, "invoice not found")
    return _serialize(db, invoice)


@router.get("", response_model=list[InvoiceOut])
def list_invoices(contract_id: int | None = None, db: Session = Depends(get_db)) -> list[InvoiceOut]:
    stmt = select(Invoice)
    if contract_id is not None:
        stmt = stmt.where(Invoice.contract_id == contract_id)
    return [_serialize(db, inv) for inv in db.execute(stmt).scalars()]
