from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db
from app import schemas
from app.models import JournalEntry, JournalLine, Contract
from app.constants import ACCOUNT_NAMES
from app.services import (
    contract_service,
    billing_service,
    invoice_service,
    payment_service,
    refund_service,
    reversal_service,
    fx_service,
    aging_service,
)
from app.services.ledger_service import trial_balance

# ----- shared -----
def _serialize_invoice(inv) -> schemas.InvoiceOut:
    paid = inv.paid_amount
    return schemas.InvoiceOut(
        id=inv.id, invoice_no=inv.invoice_no, contract_id=inv.contract_id,
        invoice_ccy=inv.invoice_ccy, issue_date=inv.issue_date, due_date=inv.due_date,
        status=inv.status, subtotal=inv.subtotal, tax_amount=inv.tax_amount,
        rounding_difference=inv.rounding_difference, total_amount=inv.total_amount,
        paid_amount=paid, balance=inv.total_amount - paid,
        fx_version_used=inv.fx_version_used, memo=inv.memo or "",
        lines=[
            schemas.InvoiceLineOut(
                id=l.id, charge_type=l.charge_type, description=l.description or "",
                quantity=l.quantity, unit_price=l.unit_price,
                gross_amount=l.gross_amount, discount_amount=l.discount_amount,
                sla_penalty_amount=l.sla_penalty_amount, net_amount=l.net_amount,
                fx_version_used=l.fx_version_used,
            ) for l in inv.lines
        ],
        created_at=inv.created_at,
    )


# ----- FX -----
fx_router = APIRouter(prefix="/fx", tags=["fx"])


@fx_router.post("/versions", response_model=schemas.FxVersionOut)
def create_fx_version(data: schemas.FxVersionCreate, db: Session = Depends(get_db)):
    from app.models import FxVersion, FxRate
    exists = db.scalar(select(FxVersion).where(FxVersion.version == data.version))
    if exists is not None:
        raise HTTPException(409, f"FX version {data.version} already exists")
    v = FxVersion(version=data.version, effective_date=data.effective_date, note=data.note or "")
    for r in data.rates:
        v.rates.append(FxRate(from_ccy=r.from_ccy.upper(), to_ccy=r.to_ccy.upper(), rate=r.rate))
    db.add(v)
    db.commit()
    db.refresh(v)
    return v


@fx_router.get("/versions", response_model=list[schemas.FxVersionOut])
def list_fx_versions(db: Session = Depends(get_db)):
    from app.models import FxVersion
    return list(db.scalars(select(FxVersion).order_by(FxVersion.version.desc())).all())


@fx_router.get("/rate")
def get_rate(from_ccy: str, to_ccy: str, business_date: date, db: Session = Depends(get_db)):
    try:
        rate, vid = fx_service.resolve_rate(db, from_ccy, to_ccy, business_date)
    except Exception as e:
        raise HTTPException(400, str(e))
    return {"from_ccy": from_ccy.upper(), "to_ccy": to_ccy.upper(), "business_date": business_date,
            "rate": rate, "fx_version_id": vid}


# ----- Contracts & milestones -----
contract_router = APIRouter(prefix="/contracts", tags=["contracts"])


@contract_router.post("", response_model=schemas.ContractOut)
def create_contract(data: schemas.ContractCreate, db: Session = Depends(get_db)):
    c = contract_service.create_contract(db, data)
    db.commit()
    db.refresh(c)
    return c


@contract_router.get("", response_model=list[schemas.ContractOut])
def list_contracts(db: Session = Depends(get_db)):
    return contract_service.list_contracts(db)


@contract_router.get("/{contract_id}", response_model=schemas.ContractOut)
def get_contract(contract_id: int, db: Session = Depends(get_db)):
    return contract_service.get_contract(db, contract_id)


@contract_router.patch("/{contract_id}", response_model=schemas.ContractOut)
def update_contract(contract_id: int, data: schemas.ContractUpdate, db: Session = Depends(get_db)):
    if data.status is not None:
        contract_service.update_contract_status(db, contract_id, data.status)
    db.commit()
    return contract_service.get_contract(db, contract_id)


@contract_router.post("/{contract_id}/milestones", response_model=schemas.MilestoneOut)
def add_milestone(contract_id: int, data: schemas.MilestoneCreate, db: Session = Depends(get_db)):
    m = contract_service.add_milestone(db, contract_id, data)
    db.commit()
    db.refresh(m)
    return m


@contract_router.post("/milestones/{milestone_id}/complete", response_model=schemas.MilestoneOut)
def complete_milestone(milestone_id: int, data: schemas.MilestoneComplete, db: Session = Depends(get_db)):
    m = contract_service.complete_milestone(db, milestone_id, data.completed_date)
    db.commit()
    db.refresh(m)
    return m


# ----- Tiered discounts -----
tier_router = APIRouter(prefix="/tiered-discounts", tags=["billing"])


@tier_router.post("", response_model=schemas.TieredDiscountOut)
def create_tiered(data: schemas.TieredDiscountCreate, db: Session = Depends(get_db)):
    td = billing_service.create_tiered_discount(db, data)
    db.commit()
    db.refresh(td)
    return td


@tier_router.get("", response_model=list[schemas.TieredDiscountOut])
def list_tiered(db: Session = Depends(get_db)):
    return billing_service.list_tiered_discounts(db)


# ----- Billing / charge lines -----
billing_router = APIRouter(prefix="/billing", tags=["billing"])


@billing_router.post("/contracts/{contract_id}/charges", response_model=schemas.ChargeLineOut)
def create_charge(contract_id: int, data: schemas.ChargeLineCreate, db: Session = Depends(get_db)):
    ln = billing_service.create_charge_line(db, contract_id, data)
    db.commit()
    db.refresh(ln)
    return ln


@billing_router.get("/charges", response_model=list[schemas.ChargeLineOut])
def list_charges(contract_id: Optional[int] = None, uninvoiced_only: bool = False, db: Session = Depends(get_db)):
    return billing_service.list_charge_lines(db, contract_id=contract_id, uninvoiced_only=uninvoiced_only)


# ----- Invoices -----
invoice_router = APIRouter(prefix="/invoices", tags=["invoices"])


@invoice_router.post("", response_model=schemas.InvoiceOut)
def create_invoice(data: schemas.InvoiceCreate, db: Session = Depends(get_db)):
    inv = invoice_service.create_invoice(db, data)
    db.commit()
    db.refresh(inv)
    return _serialize_invoice(inv)


@invoice_router.post("/{invoice_id}/issue", response_model=schemas.InvoiceOut)
def issue_invoice(invoice_id: int, data: schemas.InvoiceIssue, db: Session = Depends(get_db)):
    inv = invoice_service.issue_invoice(db, invoice_id, data)
    db.commit()
    db.refresh(inv)
    return _serialize_invoice(inv)


@invoice_router.post("/{invoice_id}/void", response_model=schemas.InvoiceOut)
def void_invoice(invoice_id: int, db: Session = Depends(get_db)):
    inv = invoice_service.void_invoice(db, invoice_id)
    db.commit()
    db.refresh(inv)
    return _serialize_invoice(inv)


@invoice_router.get("", response_model=list[schemas.InvoiceOut])
def list_invoices(contract_id: Optional[int] = None, status: Optional[str] = None, db: Session = Depends(get_db)):
    return [_serialize_invoice(i) for i in invoice_service.list_invoices(db, contract_id, status)]


@invoice_router.get("/{invoice_id}", response_model=schemas.InvoiceOut)
def get_invoice(invoice_id: int, db: Session = Depends(get_db)):
    return _serialize_invoice(invoice_service.get_invoice(db, invoice_id))


# ----- Payments -----
payment_router = APIRouter(prefix="/payments", tags=["payments"])


@payment_router.post("", response_model=schemas.PaymentOut)
def create_payment(data: schemas.PaymentCreate, db: Session = Depends(get_db)):
    p = payment_service.create_payment(db, data)
    db.commit()
    db.refresh(p)
    return p


@payment_router.get("", response_model=list[schemas.PaymentOut])
def list_payments(contract_id: Optional[int] = None, db: Session = Depends(get_db)):
    return payment_service.list_payments(db, contract_id)


@payment_router.get("/{payment_id}", response_model=schemas.PaymentOut)
def get_payment(payment_id: int, db: Session = Depends(get_db)):
    return payment_service.get_payment(db, payment_id)


# ----- Refunds -----
refund_router = APIRouter(prefix="/refunds", tags=["refunds"])


@refund_router.post("", response_model=schemas.RefundOut)
def create_refund(data: schemas.RefundCreate, db: Session = Depends(get_db)):
    r = refund_service.create_refund(db, data)
    db.commit()
    db.refresh(r)
    return r


@refund_router.get("", response_model=list[schemas.RefundOut])
def list_refunds(contract_id: Optional[int] = None, db: Session = Depends(get_db)):
    return refund_service.list_refunds(db, contract_id)


# ----- Reversals -----
reversal_router = APIRouter(prefix="/reversals", tags=["reversals"])


@reversal_router.post("", response_model=schemas.ReversalOut)
def create_reversal(data: schemas.ReversalCreate, db: Session = Depends(get_db)):
    r = reversal_service.create_reversal(db, data)
    db.commit()
    db.refresh(r)
    return r


@reversal_router.get("", response_model=list[schemas.ReversalOut])
def list_reversals(contract_id: Optional[int] = None, db: Session = Depends(get_db)):
    return reversal_service.list_reversals(db, contract_id)


# ----- Trial balance / ledger / aging -----
ledger_router = APIRouter(tags=["ledger"])


@ledger_router.get("/trial-balance", response_model=list[schemas.TrialBalanceRow])
def get_trial_balance(as_of: Optional[date] = None, db: Session = Depends(get_db)):
    rows = trial_balance(db, as_of=as_of)
    out = []
    for r in rows:
        out.append(schemas.TrialBalanceRow(
            account_code=r["account_code"],
            account_name=ACCOUNT_NAMES.get(r["account_code"], r["account_code"]),
            debit=r["debit"], credit=r["credit"], balance=r["balance"],
        ))
    return out


@ledger_router.get("/journal-entries", response_model=list[schemas.JournalEntryOut])
def list_journal(event_type: Optional[str] = None, contract_id: Optional[int] = None,
                 limit: int = 100, db: Session = Depends(get_db)):
    stmt = select(JournalEntry).order_by(JournalEntry.id.desc()).limit(limit)
    if event_type:
        stmt = stmt.where(JournalEntry.event_type == event_type)
    if contract_id is not None:
        stmt = stmt.where(JournalEntry.contract_id == contract_id)
    entries = db.scalars(stmt).all()
    result = []
    for e in entries:
        lines = [
            schemas.JournalLineOut(
                account_code=l.account_code,
                account_name=ACCOUNT_NAMES.get(l.account_code, l.account_code),
                debit_native=l.debit_native, credit_native=l.credit_native,
                debit_func=l.debit_func, credit_func=l.credit_func,
                currency=l.currency, invoice_id=l.invoice_id, payment_id=l.payment_id,
            ) for l in e.lines
        ]
        result.append(schemas.JournalEntryOut(
            id=e.id, entry_no=e.entry_no, event_type=e.event_type, event_id=e.event_id,
            event_date=e.event_date, currency=e.currency, contract_id=e.contract_id,
            memo=e.memo or "", lines=lines,
        ))
    return result


@ledger_router.get("/aging", response_model=schemas.AgingReport)
def get_aging(as_of: date, currency: str = "USD", contract_id: Optional[int] = None,
              db: Session = Depends(get_db)):
    return aging_service.aging_report(db, as_of=as_of, currency=currency, contract_id=contract_id)
