from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Optional

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.decimal_utils import (
    D0, D1, to_decimal, quantize_money, quantize_rate, convert_currency,
)
from app.models import (
    Contract, ChargeLine, Invoice, InvoiceLine, JournalEntry,
)
from app.constants import InvoiceStatus, ChargeType, AccountCode, CHARGE_REVENUE_ACCOUNT
from app.services.numbering import next_invoice_no
from app.services.fx_service import resolve_rate
from app.services.ledger_service import create_entry, LineSpec, recompute_invoice_paid
from app import schemas


def _get_contract(db: Session, contract_id: int) -> Contract:
    c = db.get(Contract, contract_id)
    if c is None:
        raise HTTPException(404, "Contract not found")
    return c


def _get_invoice(db: Session, invoice_id: int) -> Invoice:
    inv = db.get(Invoice, invoice_id)
    if inv is None:
        raise HTTPException(404, "Invoice not found")
    return inv


def create_invoice(db: Session, data: schemas.InvoiceCreate) -> Invoice:
    contract = _get_contract(db, data.contract_id)
    inv_ccy = data.invoice_ccy.upper()
    func_ccy = contract.contract_ccy.upper()

    if not data.charge_line_ids:
        raise HTTPException(400, "At least one charge line is required")

    lines: list[ChargeLine] = []
    for lid in data.charge_line_ids:
        ln = db.get(ChargeLine, lid)
        if ln is None:
            raise HTTPException(404, f"Charge line {lid} not found")
        if ln.contract_id != contract.id:
            raise HTTPException(400, f"Charge line {lid} does not belong to contract")
        if ln.invoiced:
            raise HTTPException(400, f"Charge line {lid} already invoiced")
        lines.append(ln)

    business_date = data.issue_date or date.today()
    rate, fxv = resolve_rate(db, func_ccy, inv_ccy, business_date)
    inv_rate_inverse = quantize_rate(D1 / rate) if rate != D0 else D0

    inv_lines: list[InvoiceLine] = []
    subtotal_native = D0
    sum_net_unrounded = D0
    sum_net_func = D0

    for ln in lines:
        net_c = to_decimal(ln.net_amount)
        gross_c = to_decimal(ln.gross_amount)
        disc_c = to_decimal(ln.discount_amount)
        pen_c = to_decimal(ln.sla_penalty_amount)

        net_unrounded = net_c * rate
        net_i = quantize_money(net_unrounded, inv_ccy)
        gross_i = quantize_money(gross_c * rate, inv_ccy)
        disc_i = quantize_money(disc_c * rate, inv_ccy)
        pen_i = quantize_money(pen_c * rate, inv_ccy)

        sum_net_unrounded += net_unrounded
        subtotal_native += net_i
        sum_net_func += net_c

        il = InvoiceLine(
            charge_line_id=ln.id,
            charge_type=ln.charge_type,
            description=ln.description or ln.charge_type,
            quantity=ln.quantity,
            unit_price=ln.unit_price,
            gross_amount=gross_i,
            discount_amount=disc_i,
            sla_penalty_amount=pen_i,
            net_amount=net_i,
            fx_version_used=fxv,
        )
        inv_lines.append(il)
        ln.invoiced = True

    subtotal_native = quantize_money(subtotal_native, inv_ccy)
    rounding_diff = subtotal_native - quantize_money(sum_net_unrounded, inv_ccy)
    rounding_diff = quantize_money(rounding_diff, inv_ccy)

    tax = quantize_money(to_decimal(data.tax_amount), inv_ccy)
    total = quantize_money(subtotal_native + tax + rounding_diff, inv_ccy)

    # functional amounts (contract ccy)
    tax_func = quantize_money(tax * inv_rate_inverse, func_ccy)
    total_func = quantize_money(total * inv_rate_inverse, func_ccy)

    invoice = Invoice(
        invoice_no=next_invoice_no(db),
        contract_id=contract.id,
        invoice_ccy=inv_ccy,
        issue_date=data.issue_date,
        due_date=data.due_date,
        status=InvoiceStatus.DRAFT.value,
        subtotal=subtotal_native,
        tax_amount=tax,
        rounding_difference=rounding_diff,
        total_amount=total,
        paid_amount=D0,
        fx_version_used=fxv,
        memo=data.memo or "",
        lines=inv_lines,
    )
    db.add(invoice)
    db.flush()

    for ln, il in zip(lines, inv_lines):
        ln.invoice_line_id = il.id

    return invoice


def issue_invoice(db: Session, invoice_id: int, data: schemas.InvoiceIssue) -> Invoice:
    inv = _get_invoice(db, invoice_id)
    if inv.status == InvoiceStatus.VOID.value:
        raise HTTPException(400, "Cannot issue a voided invoice")
    if inv.status == InvoiceStatus.SETTLED.value:
        raise HTTPException(400, "Invoice already settled")
    if inv.status == InvoiceStatus.ISSUED.value or inv.status == InvoiceStatus.PARTIAL.value:
        raise HTTPException(400, f"Invoice already issued (status={inv.status})")

    inv.issue_date = data.issue_date
    if data.due_date is not None:
        inv.due_date = data.due_date
    elif inv.due_date is None:
        inv.due_date = data.issue_date
    inv.status = InvoiceStatus.ISSUED.value

    contract = _get_contract(db, inv.contract_id)
    func_ccy = contract.contract_ccy.upper()

    # Build the journal entry (immutable). Currency = invoice currency.
    rate, _ = resolve_rate(db, func_ccy, inv.invoice_ccy, data.issue_date)
    inv_rate_inverse = quantize_rate(D1 / rate) if rate != D0 else D0

    # Per-line revenue credits
    revenue_by_type: dict[str, Decimal] = {}
    revenue_func_by_type: dict[str, Decimal] = {}
    for il in inv.lines:
        revenue_by_type[il.charge_type] = revenue_by_type.get(il.charge_type, D0) + to_decimal(il.net_amount)
        # func = net_i / rate, per line rounded
        net_func_line = quantize_money(to_decimal(il.net_amount) * inv_rate_inverse, func_ccy)
        revenue_func_by_type[il.charge_type] = revenue_func_by_type.get(il.charge_type, D0) + net_func_line

    lines: list[LineSpec] = []

    # AR debit = total (native) / total_func (func)
    total_func = quantize_money(to_decimal(inv.total_amount) * inv_rate_inverse, func_ccy)
    lines.append(LineSpec(
        account=AccountCode.AR,
        debit_native=inv.total_amount,
        debit_func=total_func,
        invoice_id=inv.id,
    ))

    # Revenue credits by type
    for ctype, amt in revenue_by_type.items():
        acct = CHARGE_REVENUE_ACCOUNT.get(ChargeType(ctype), AccountCode.REVENUE_USAGE)
        lines.append(LineSpec(
            account=acct.value,
            credit_native=amt,
            credit_func=revenue_func_by_type[ctype],
            invoice_id=inv.id,
        ))

    # Tax
    if inv.tax_amount != D0:
        tax_func = quantize_money(to_decimal(inv.tax_amount) * inv_rate_inverse, func_ccy)
        lines.append(LineSpec(
            account=AccountCode.TAX_PAYABLE,
            credit_native=inv.tax_amount,
            credit_func=tax_func,
            invoice_id=inv.id,
        ))

    # Native rounding difference
    if inv.rounding_difference != D0:
        rd = to_decimal(inv.rounding_difference)
        if rd > 0:
            lines.append(LineSpec(account=AccountCode.ROUNDING, credit_native=rd))
        else:
            lines.append(LineSpec(account=AccountCode.ROUNDING, debit_native=-rd))

    # Functional rounding plug (balances functional currency)
    sum_func_credits = sum(revenue_func_by_type.values(), D0)
    if inv.tax_amount != D0:
        sum_func_credits += quantize_money(to_decimal(inv.tax_amount) * inv_rate_inverse, func_ccy)
    func_plug = total_func - sum_func_credits
    func_plug = quantize_money(func_plug, func_ccy)
    if func_plug != D0:
        if func_plug > 0:
            lines.append(LineSpec(account=AccountCode.ROUNDING, credit_func=func_plug))
        else:
            lines.append(LineSpec(account=AccountCode.ROUNDING, debit_func=-func_plug))

    create_entry(
        db,
        event_type="INVOICE_ISSUED",
        event_id=inv.id,
        event_date=inv.issue_date,
        currency=inv.invoice_ccy,
        contract_id=inv.contract_id,
        memo=f"Invoice {inv.invoice_no} issued",
        lines=lines,
        fx_version=inv.fx_version_used,
    )

    db.flush()
    return inv


def void_invoice(db: Session, invoice_id: int) -> Invoice:
    """Void an invoice. Allowed only from DRAFT, or from ISSUED with zero paid amount.
    Settled/Partial invoices must be refunded or reversed first."""
    inv = _get_invoice(db, invoice_id)
    if inv.status == InvoiceStatus.VOID.value:
        return inv
    if inv.status == InvoiceStatus.DRAFT.value:
        # no journal entry exists yet, just mark void
        inv.status = InvoiceStatus.VOID.value
        for ln in inv.lines:
            if ln.charge_line_id is not None:
                cl = db.get(ChargeLine, ln.charge_line_id)
                if cl is not None:
                    cl.invoiced = False
                    cl.invoice_line_id = None
        db.flush()
        return inv
    if inv.status == InvoiceStatus.ISSUED.value:
        paid = recompute_invoice_paid(db, inv)
        if paid != D0:
            raise HTTPException(400, "Cannot void an issued invoice that has payments. Refund or reverse first.")
        # Reverse the issuing journal entry by writing a contra entry (do NOT delete).
        _void_journal_contra(db, inv)
        inv.status = InvoiceStatus.VOID.value
        for ln in inv.lines:
            if ln.charge_line_id is not None:
                cl = db.get(ChargeLine, ln.charge_line_id)
                if cl is not None:
                    cl.invoiced = False
                    cl.invoice_line_id = None
        inv.paid_amount = D0
        db.flush()
        return inv
    raise HTTPException(400, f"Cannot void invoice in status {inv.status}")


def _void_journal_contra(db: Session, inv: Invoice):
    """Create a reversing journal entry that mirrors the INVOICE_ISSUED entry (swapped Dr/Cr)."""
    contract = _get_contract(db, inv.contract_id)
    orig = db.scalar(
        select(JournalEntry).where(
            JournalEntry.event_type == "INVOICE_ISSUED",
            JournalEntry.event_id == inv.id,
        ).order_by(JournalEntry.id.desc())
    )
    if orig is None:
        return
    lines: list[LineSpec] = []
    for jl in orig.lines:
        dr_n = to_decimal(jl.debit_native)
        cr_n = to_decimal(jl.credit_native)
        dr_f = to_decimal(jl.debit_func)
        cr_f = to_decimal(jl.credit_func)
        # swap
        lines.append(LineSpec(
            account=jl.account_code,
            debit_native=cr_n,
            credit_native=dr_n,
            debit_func=cr_f,
            credit_func=dr_f,
            invoice_id=jl.invoice_id,
            payment_id=jl.payment_id,
        ))
    create_entry(
        db,
        event_type="INVOICE_ISSUED",
        event_id=inv.id,
        event_date=date.today(),
        currency=inv.invoice_ccy,
        contract_id=inv.contract_id,
        memo=f"Invoice {inv.invoice_no} voided (contra entry)",
        lines=lines,
        fx_version=inv.fx_version_used,
    )


def get_invoice(db: Session, invoice_id: int) -> Invoice:
    return _get_invoice(db, invoice_id)


def list_invoices(db: Session, contract_id: Optional[int] = None, status: Optional[str] = None) -> list[Invoice]:
    stmt = select(Invoice).order_by(Invoice.id)
    if contract_id is not None:
        stmt = stmt.where(Invoice.contract_id == contract_id)
    if status is not None:
        stmt = stmt.where(Invoice.status == status)
    return list(db.scalars(stmt).all())


def update_status_after_payment(db: Session, inv: Invoice):
    """Recompute paid total from ledger and set status to PARTIAL or SETTLED."""
    paid = recompute_invoice_paid(db, inv)
    total = to_decimal(inv.total_amount)
    if paid >= total and total > D0:
        inv.paid_amount = total
        inv.status = InvoiceStatus.SETTLED.value
    elif paid > D0:
        inv.paid_amount = paid
        inv.status = InvoiceStatus.PARTIAL.value
    else:
        inv.paid_amount = D0
        inv.status = InvoiceStatus.ISSUED.value
    db.flush()
