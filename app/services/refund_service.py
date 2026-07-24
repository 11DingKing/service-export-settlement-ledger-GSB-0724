from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Optional

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.decimal_utils import D0, D1, to_decimal, quantize_money
from app.models import Contract, Invoice, Payment, PaymentAllocation, Refund
from app.constants import InvoiceStatus, AccountCode
from app.services.numbering import next_refund_no
from app.services.fx_service import resolve_rate
from app.services.ledger_service import create_entry, LineSpec, recompute_invoice_paid
from app.services.invoice_service import update_status_after_payment
from app import schemas


def _get_payment(db: Session, payment_id: int) -> Payment:
    p = db.get(Payment, payment_id)
    if p is None:
        raise HTTPException(404, "Payment not found")
    return p


def _get_refund(db: Session, refund_id: int) -> Refund:
    r = db.get(Refund, refund_id)
    if r is None:
        raise HTTPException(404, "Refund not found")
    return r


def list_refunds(db: Session, contract_id: Optional[int] = None) -> list[Refund]:
    stmt = select(Refund).order_by(Refund.id)
    if contract_id is not None:
        stmt = stmt.where(Refund.contract_id == contract_id)
    return list(db.scalars(stmt).all())


def create_refund(db: Session, data: schemas.RefundCreate) -> Refund:
    # Lock the payment row up-front.
    payment = db.scalar(select(Payment).where(Payment.id == data.payment_id).with_for_update())
    if payment is None:
        raise HTTPException(404, "Payment not found")
    pmt_ccy = payment.payment_ccy.upper()
    refund_amt = quantize_money(to_decimal(data.amount), pmt_ccy)
    if refund_amt <= D0:
        raise HTTPException(400, "Refund amount must be positive")

    already_refunded = to_decimal(payment.refunded_amount)
    if refund_amt > to_decimal(payment.amount) - already_refunded:
        raise HTTPException(
            400,
            f"Refund {refund_amt} exceeds refundable amount "
            f"{quantize_money(to_decimal(payment.amount) - already_refunded, pmt_ccy)}",
        )

    contract = db.get(Contract, payment.contract_id)
    if contract is None:
        raise HTTPException(404, "Contract not found")
    func_ccy = contract.contract_ccy.upper()

    allocations = list(payment.allocations)
    if not allocations:
        raise HTTPException(400, "Payment has no allocations to refund against")
    invoice_ids = sorted({a.invoice_id for a in allocations})
    locked_invoices: dict[int, Invoice] = {}
    for iid in invoice_ids:
        inv = db.scalar(select(Invoice).where(Invoice.id == iid).with_for_update())
        if inv is None:
            raise HTTPException(404, f"Invoice {iid} not found")
        locked_invoices[iid] = inv

    # Pro-rata refund across allocations based on payment-ccy amounts.
    total_alloc_p = sum((to_decimal(a.amount_payment_ccy) for a in allocations), D0)
    if total_alloc_p <= D0:
        raise HTTPException(400, "Payment allocations sum to zero")

    # FX at refund date for cash outflow
    rate_pf, fxv = resolve_rate(db, pmt_ccy, func_ccy, data.refund_date)
    cash_func = quantize_money(refund_amt * rate_pf, func_ccy)

    remaining = refund_amt
    refund_lines: list[LineSpec] = []
    per_alloc_refund_p: dict[int, Decimal] = {}
    per_alloc_refund_i: dict[int, Decimal] = {}
    per_alloc_refund_func: dict[int, Decimal] = {}

    for idx, alloc in enumerate(allocations):
        share = to_decimal(alloc.amount_payment_ccy) / total_alloc_p
        if idx == len(allocations) - 1:
            refund_p = remaining
        else:
            refund_p = quantize_money(refund_amt * share, pmt_ccy)
            if refund_p > remaining:
                refund_p = remaining
        refund_p = quantize_money(refund_p, pmt_ccy)
        if refund_p <= D0:
            per_alloc_refund_p[alloc.id] = D0
            per_alloc_refund_i[alloc.id] = D0
            per_alloc_refund_func[alloc.id] = D0
            continue
        remaining = quantize_money(remaining - refund_p, pmt_ccy)

        # Convert back to invoice ccy using the original allocation rate (same FX snapshot)
        rate_pi = to_decimal(alloc.fx_rate_payment_to_invoice)
        refund_i = quantize_money(refund_p * rate_pi, locked_invoices[alloc.invoice_id].invoice_ccy.upper())

        # Func: use the same func-per-pmt-unit as the original allocation
        pmt_to_func_rate = to_decimal(alloc.amount_func_ccy) / to_decimal(alloc.amount_payment_ccy) if to_decimal(alloc.amount_payment_ccy) > D0 else D0
        refund_func = quantize_money(refund_p * pmt_to_func_rate, func_ccy)

        per_alloc_refund_p[alloc.id] = refund_p
        per_alloc_refund_i[alloc.id] = refund_i
        per_alloc_refund_func[alloc.id] = refund_func

        inv = locked_invoices[alloc.invoice_id]
        if refund_i > D0:
            refund_lines.append(LineSpec(
                account=AccountCode.AR,
                debit_native=refund_i,
                debit_func=refund_func,
                currency=inv.invoice_ccy.upper(),
                invoice_id=inv.id,
                payment_id=payment.id,
            ))

    # Cash outflow
    refund_lines.insert(0, LineSpec(
        account=AccountCode.CASH,
        credit_native=refund_amt,
        credit_func=cash_func,
        currency=pmt_ccy,
        payment_id=payment.id,
    ))

    # FX plug (functional currency)
    sum_ar_func = sum(per_alloc_refund_func.values(), D0)
    fx_plug = quantize_money(cash_func - sum_ar_func, func_ccy)
    if fx_plug != D0:
        if fx_plug > 0:
            refund_lines.append(LineSpec(account=AccountCode.FX_GAIN_LOSS, debit_func=fx_plug))
        else:
            refund_lines.append(LineSpec(account=AccountCode.FX_GAIN_LOSS, credit_func=-fx_plug))

    refund = Refund(
        refund_no=next_refund_no(db),
        payment_id=payment.id,
        contract_id=payment.contract_id,
        amount=refund_amt,
        refund_date=data.refund_date,
        reason=data.reason or "",
        fx_version_used=fxv,
    )
    db.add(refund)
    db.flush()

    je = create_entry(
        db,
        event_type="REFUND",
        event_id=refund.id,
        event_date=data.refund_date,
        currency=pmt_ccy,
        contract_id=payment.contract_id,
        memo=f"Refund {refund.refund_no} against payment {payment.payment_no}",
        lines=refund_lines,
        fx_version=fxv,
    )
    refund.journal_entry_id = je.id

    payment.refunded_amount = quantize_money(to_decimal(payment.refunded_amount) + refund_amt, pmt_ccy)

    # Recompute invoice statuses (balances derived from ledger)
    for iid in invoice_ids:
        update_status_after_payment(db, locked_invoices[iid])

    db.flush()
    return refund
