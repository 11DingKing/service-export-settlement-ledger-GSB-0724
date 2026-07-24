from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Optional

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.decimal_utils import (
    D0, D1, to_decimal, quantize_money, quantize_rate, safe_sub,
)
from app.models import Contract, Invoice, Payment, PaymentAllocation, Refund
from app.constants import InvoiceStatus, AccountCode
from app.services.numbering import next_payment_no
from app.services.fx_service import resolve_rate, rate_for_version
from app.services.ledger_service import create_entry, LineSpec, invoice_outstanding, recompute_invoice_paid
from app.services.invoice_service import update_status_after_payment
from app import schemas


def _get_contract(db: Session, contract_id: int) -> Contract:
    c = db.get(Contract, contract_id)
    if c is None:
        raise HTTPException(404, "Contract not found")
    return c


def get_payment(db: Session, payment_id: int) -> Payment:
    p = db.get(Payment, payment_id)
    if p is None:
        raise HTTPException(404, "Payment not found")
    return p


def list_payments(db: Session, contract_id: Optional[int] = None) -> list[Payment]:
    stmt = select(Payment).order_by(Payment.id)
    if contract_id is not None:
        stmt = stmt.where(Payment.contract_id == contract_id)
    return list(db.scalars(stmt).all())


def _lock_invoices(db: Session, invoice_ids: list[int]) -> dict[int, Invoice]:
    """Lock the given invoices in id-order to prevent deadlocks; return map id->Invoice."""
    invoice_ids = sorted(set(invoice_ids))
    result: dict[int, Invoice] = {}
    for iid in invoice_ids:
        inv = db.scalar(select(Invoice).where(Invoice.id == iid).with_for_update())
        if inv is None:
            raise HTTPException(404, f"Invoice {iid} not found")
        result[iid] = inv
    return result


def create_payment(db: Session, data: schemas.PaymentCreate) -> Payment:
    contract = _get_contract(db, data.contract_id)
    func_ccy = contract.contract_ccy.upper()
    pmt_ccy = data.payment_ccy.upper()
    amount = quantize_money(to_decimal(data.amount), pmt_ccy)
    if amount <= D0:
        raise HTTPException(400, "Payment amount must be positive")

    # Idempotency: if external_txn_id already recorded, return the existing payment.
    existing = db.scalar(select(Payment).where(Payment.external_txn_id == data.external_txn_id))
    if existing is not None:
        db.expire_all()
        return existing

    # Build target list: if no allocations specified, auto FIFO across unpaid invoices of contract.
    alloc_specs = list(data.allocations)
    if not alloc_specs:
        invs = db.scalars(
            select(Invoice)
            .where(
                Invoice.contract_id == contract.id,
                Invoice.status.in_([InvoiceStatus.ISSUED.value, InvoiceStatus.PARTIAL.value]),
            )
            .order_by(Invoice.issue_date, Invoice.id)
        ).all()
        for inv in invs:
            alloc_specs.append(schemas.AllocationIn(invoice_id=inv.id, amount_invoice_ccy=None))

    if not alloc_specs:
        raise HTTPException(400, "No eligible invoices to allocate the payment against")

    target_invoice_ids = [a.invoice_id for a in alloc_specs]
    locked = _lock_invoices(db, target_invoice_ids)

    # Validate contracts/ccy match
    for inv in locked.values():
        if inv.contract_id != contract.id:
            raise HTTPException(400, f"Invoice {inv.id} does not belong to contract {contract.id}")
        if inv.status not in (InvoiceStatus.ISSUED.value, InvoiceStatus.PARTIAL.value):
            raise HTTPException(400, f"Invoice {inv.id} not allocatable (status={inv.status})")

    # Resolve FX: payment ccy -> func ccy at payment date
    try:
        rate_pf, fxv = resolve_rate(db, pmt_ccy, func_ccy, data.payment_date)
    except Exception as e:
        raise HTTPException(400, f"FX error: {e}")

    payment = Payment(
        payment_no=next_payment_no(db),
        contract_id=contract.id,
        external_txn_id=data.external_txn_id,
        payment_ccy=pmt_ccy,
        amount=amount,
        payment_date=data.payment_date,
        fx_version_used=fxv,
        memo=data.memo or "",
    )
    db.add(payment)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        existing = db.scalar(select(Payment).where(Payment.external_txn_id == data.external_txn_id))
        if existing is not None:
            return existing
        raise

    remaining_pmt = amount
    allocations: list[PaymentAllocation] = []
    je_lines: list[LineSpec] = []

    for spec in alloc_specs:
        inv = locked[spec.invoice_id]
        inv_ccy = inv.invoice_ccy.upper()

        # rate pmt -> inv (how much invoice ccy per 1 payment ccy)
        try:
            rate_pi, _ = resolve_rate(db, pmt_ccy, inv_ccy, data.payment_date)
        except Exception as e:
            raise HTTPException(400, f"FX error for invoice {inv.id}: {e}")

        outstanding = quantize_money(invoice_outstanding(db, inv.id, inv_ccy), inv_ccy)
        if outstanding <= D0:
            if spec.amount_invoice_ccy is not None:
                raise HTTPException(400, f"Invoice {inv.id} has no outstanding balance")
            continue

        if spec.amount_invoice_ccy is not None:
            want_i = quantize_money(to_decimal(spec.amount_invoice_ccy), inv_ccy)
            if want_i <= D0:
                raise HTTPException(400, "Allocation amount must be positive")
            if want_i > outstanding:
                raise HTTPException(
                    400,
                    f"Allocation {want_i} {inv_ccy} exceeds outstanding {outstanding} {inv_ccy} on invoice {inv.id}",
                )
            # payment-ccy cost of this allocation
            want_p = quantize_money(want_i / rate_pi, pmt_ccy)
            if want_p > remaining_pmt:
                raise HTTPException(
                    400,
                    f"Insufficient payment amount: need {want_p} {pmt_ccy} but only {remaining_pmt} {pmt_ccy} remaining",
                )
            amount_i = want_i
            amount_p = want_p
        else:
            # auto: allocate min(outstanding, remaining_pmt*rate_pi) in inv ccy
            max_i = quantize_money(remaining_pmt * rate_pi, inv_ccy)
            amount_i = quantize_money(min(outstanding, max_i), inv_ccy)
            if amount_i <= D0:
                continue
            amount_p = quantize_money(amount_i / rate_pi, pmt_ccy)
            if amount_p > remaining_pmt:
                amount_p = remaining_pmt
                amount_i = quantize_money(amount_p * rate_pi, inv_ccy)

        remaining_pmt = quantize_money(remaining_pmt - amount_p, pmt_ccy)

        # functional amount of AR relief uses the HISTORICAL invoice FX version
        try:
            rate_if_hist = rate_for_version(db, inv.fx_version_used, inv_ccy, func_ccy)
        except Exception as e:
            raise HTTPException(400, f"FX historical error for invoice {inv.id}: {e}")
        ar_func = quantize_money(amount_i * rate_if_hist, func_ccy)

        alloc = PaymentAllocation(
            payment_id=payment.id,
            invoice_id=inv.id,
            amount_payment_ccy=amount_p,
            amount_invoice_ccy=amount_i,
            amount_func_ccy=ar_func,
            fx_rate_payment_to_invoice=rate_pi,
            fx_rate_invoice_to_func=rate_if_hist,
            fx_version_used=fxv,
        )
        db.add(alloc)
        allocations.append(alloc)

        # Journal: Cr AR (invoice ccy) / Dr Cash portion in func
        je_lines.append(LineSpec(
            account=AccountCode.AR,
            credit_native=amount_i,
            credit_func=ar_func,
            currency=inv_ccy,
            invoice_id=inv.id,
            payment_id=payment.id,
        ))

    # Residual unapplied cash (native pmt_ccy)
    residual = remaining_pmt
    residual_func = quantize_money(residual * rate_pf, func_ccy) if residual > D0 else D0
    if residual > D0:
        je_lines.append(LineSpec(
            account=AccountCode.UNAPPLIED_CASH,
            credit_native=residual,
            credit_func=residual_func,
            currency=pmt_ccy,
            payment_id=payment.id,
        ))

    # Debit cash total (payment ccy) in native and func
    total_cash_func = quantize_money(to_decimal(payment.amount) * rate_pf, func_ccy)
    je_lines.insert(0, LineSpec(
        account=AccountCode.CASH,
        debit_native=payment.amount,
        debit_func=total_cash_func,
        currency=pmt_ccy,
        payment_id=payment.id,
    ))

    # FX gain/loss plug to balance functional currency
    sum_ar_func = sum((to_decimal(a.amount_func_ccy) for a in allocations), D0)
    fx_plug = quantize_money(total_cash_func - sum_ar_func - residual_func, func_ccy)
    if fx_plug != D0:
        if fx_plug > 0:
            je_lines.append(LineSpec(account=AccountCode.FX_GAIN_LOSS, credit_func=fx_plug))
        else:
            je_lines.append(LineSpec(account=AccountCode.FX_GAIN_LOSS, debit_func=-fx_plug))

    if not allocations and residual <= D0:
        db.rollback()
        raise HTTPException(400, "Payment did not allocate to any invoice")

    create_entry(
        db,
        event_type="PAYMENT_RECEIVED",
        event_id=payment.id,
        event_date=data.payment_date,
        currency=pmt_ccy,
        contract_id=contract.id,
        memo=f"Payment {payment.payment_no} (ext={payment.external_txn_id})",
        lines=je_lines,
        fx_version=fxv,
    )

    # Update invoice statuses
    for alloc in allocations:
        inv = locked[alloc.invoice_id]
        update_status_after_payment(db, inv)

    db.flush()
    return payment
