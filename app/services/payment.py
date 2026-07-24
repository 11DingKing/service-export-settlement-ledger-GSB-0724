"""Payment application, prepayments, refunds and write-offs (reversals).

Concurrency & idempotency guarantees:

* **Idempotency** — the same external processor reference (``external_ref``) is
  accepted only once. A duplicate submission returns the already-recorded
  payment without posting a second journal entry. A unique DB constraint is the
  backstop for races.
* **Concurrent settlement** — before applying a payment we take a ``SELECT ...
  FOR UPDATE`` row lock on the invoice and recompute the outstanding receivable
  from the ledger, so two concurrent requests can never collect more than the
  outstanding amount.
"""
from __future__ import annotations

import datetime as dt
from decimal import Decimal

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import (
    Account,
    Contract,
    Invoice,
    InvoiceStatus,
    JournalEntryType,
    Payment,
    PaymentStatus,
    Refund,
    WriteOff,
)
from app.services import invoice as invoice_service
from app.services import ledger
from app.services.fx import resolve_rate
from app.services.ledger import Posting
from app.services.money import ZERO, round_money, to_decimal


class PaymentError(ValueError):
    """Raised on invalid payment/refund/write-off operations."""


def _lock_invoice(db: Session, invoice_id: int) -> Invoice:
    """Row-lock an invoice for the duration of the transaction.

    On PostgreSQL this is a real ``SELECT ... FOR UPDATE`` row lock. On other
    backends (SQLite in tests) we emit a no-op ``UPDATE`` on the row first, which
    forces the transaction to acquire the database write lock up front, so two
    concurrent settlements serialise and the second re-reads a fresh outstanding
    balance instead of over-collecting.
    """
    if db.bind.dialect.name == "postgresql":
        stmt = select(Invoice).where(Invoice.id == invoice_id).with_for_update()
        invoice = db.execute(stmt).scalar_one_or_none()
    else:
        db.execute(update(Invoice).where(Invoice.id == invoice_id).values(id=invoice_id))
        invoice = db.get(Invoice, invoice_id)
    if invoice is None:
        raise PaymentError(f"invoice {invoice_id} not found")
    return invoice


def record_payment(
    db: Session,
    *,
    external_ref: str,
    invoice_id: int | None,
    amount: Decimal,
    currency: str,
    business_date: dt.date,
    is_prepayment: bool = False,
    contract_id: int | None = None,
) -> tuple[Payment, bool]:
    """Record an incoming payment. Returns ``(payment, created)``.

    ``created`` is False when the ``external_ref`` was already processed
    (idempotent replay).
    """
    existing = db.execute(
        select(Payment).where(Payment.external_ref == external_ref)
    ).scalar_one_or_none()
    if existing is not None:
        return existing, False

    amount = to_decimal(amount)
    if amount <= ZERO:
        raise PaymentError("payment amount must be positive")
    currency = currency.upper()

    if is_prepayment:
        return _record_prepayment(
            db,
            external_ref=external_ref,
            contract_id=contract_id,
            amount=amount,
            currency=currency,
            business_date=business_date,
        ), True

    if invoice_id is None:
        raise PaymentError("invoice_id is required for a non-prepayment payment")

    invoice = _lock_invoice(db, invoice_id)
    if invoice.status in (InvoiceStatus.DRAFT, InvoiceStatus.VOID):
        raise PaymentError(f"cannot pay an invoice in status {invoice.status.value}")

    # Convert payment currency -> invoice currency.
    resolved = resolve_rate(db, currency, invoice.currency, business_date)
    applied = round_money(amount * resolved.rate, invoice.currency)

    outstanding = ledger.invoice_receivable_balance(db, invoice)
    if applied > outstanding:
        raise PaymentError(
            f"payment {applied} {invoice.currency} exceeds outstanding {outstanding} {invoice.currency}"
        )

    payment = Payment(
        external_ref=external_ref,
        invoice_id=invoice.id,
        contract_id=invoice.contract_id,
        amount=amount,
        currency=currency,
        business_date=business_date,
        fx_version=resolved.version,
        fx_rate=resolved.rate,
        applied_amount=applied,
        applied_currency=invoice.currency,
        status=PaymentStatus.APPLIED,
        is_prepayment=False,
    )
    db.add(payment)
    try:
        db.flush()
    except IntegrityError:
        # Lost the race on external_ref; return the winner idempotently.
        db.rollback()
        winner = db.execute(
            select(Payment).where(Payment.external_ref == external_ref)
        ).scalar_one()
        return winner, False

    entry = ledger.post_entry(
        db,
        entry_type=JournalEntryType.PAYMENT,
        currency=invoice.currency,
        business_date=business_date,
        postings=[
            Posting(account=Account.CASH, debit=applied, invoice_id=invoice.id),
            Posting(account=Account.ACCOUNTS_RECEIVABLE, credit=applied, invoice_id=invoice.id),
        ],
        memo=f"Payment {external_ref} on invoice {invoice.number or invoice.id}",
        contract_id=invoice.contract_id,
        invoice_id=invoice.id,
    )
    payment.entry_id = entry.id
    invoice_service.refresh_status_after_payment(db, invoice)
    db.flush()
    return payment, True


def _record_prepayment(
    db: Session,
    *,
    external_ref: str,
    contract_id: int | None,
    amount: Decimal,
    currency: str,
    business_date: dt.date,
) -> Payment:
    if contract_id is None:
        raise PaymentError("contract_id is required for a prepayment")
    contract = db.get(Contract, contract_id)
    if contract is None:
        raise PaymentError(f"contract {contract_id} not found")

    resolved = resolve_rate(db, currency, contract.currency, business_date)
    applied = round_money(amount * resolved.rate, contract.currency)

    payment = Payment(
        external_ref=external_ref,
        invoice_id=None,
        contract_id=contract_id,
        amount=amount,
        currency=currency,
        business_date=business_date,
        fx_version=resolved.version,
        fx_rate=resolved.rate,
        applied_amount=applied,
        applied_currency=contract.currency,
        status=PaymentStatus.APPLIED,
        is_prepayment=True,
    )
    db.add(payment)
    db.flush()

    entry = ledger.post_entry(
        db,
        entry_type=JournalEntryType.PREPAYMENT,
        currency=contract.currency,
        business_date=business_date,
        postings=[
            Posting(account=Account.CASH, debit=applied),
            Posting(account=Account.CONTRACT_LIABILITY, credit=applied),
        ],
        memo=f"Prepayment {external_ref} on contract {contract.code}",
        contract_id=contract_id,
    )
    payment.entry_id = entry.id
    db.flush()
    return payment


def refund_payment(
    db: Session,
    *,
    payment_id: int,
    amount: Decimal,
    business_date: dt.date,
    reason: str = "",
) -> Refund:
    """Refund (part of) a collected payment. Reverses cash and restores AR.

    The total refunded against a payment cannot exceed the applied amount.
    """
    payment = db.get(Payment, payment_id)
    if payment is None:
        raise PaymentError(f"payment {payment_id} not found")
    if payment.is_prepayment:
        raise PaymentError("prepayment refunds are handled via contract liability release")

    amount = to_decimal(amount)
    if amount <= ZERO:
        raise PaymentError("refund amount must be positive")

    already = sum(
        (to_decimal(r.amount) for r in db.execute(
            select(Refund).where(Refund.payment_id == payment_id)
        ).scalars()),
        ZERO,
    )
    if round_money(already + amount, payment.applied_currency) > to_decimal(payment.applied_amount):
        raise PaymentError("refund exceeds the payment's applied amount")

    invoice = _lock_invoice(db, payment.invoice_id) if payment.invoice_id else None
    ccy = payment.applied_currency

    refund = Refund(
        payment_id=payment.id,
        invoice_id=payment.invoice_id,
        amount=amount,
        currency=ccy,
        business_date=business_date,
        reason=reason,
    )
    db.add(refund)
    db.flush()

    entry = ledger.post_entry(
        db,
        entry_type=JournalEntryType.REFUND,
        currency=ccy,
        business_date=business_date,
        postings=[
            Posting(account=Account.ACCOUNTS_RECEIVABLE, debit=amount,
                    invoice_id=payment.invoice_id),
            Posting(account=Account.CASH, credit=amount, invoice_id=payment.invoice_id),
        ],
        memo=f"Refund on payment {payment.external_ref}: {reason}",
        contract_id=payment.contract_id,
        invoice_id=payment.invoice_id,
    )
    refund.entry_id = entry.id
    if invoice is not None:
        invoice_service.refresh_status_after_payment(db, invoice)
    db.flush()
    return refund


def write_off_invoice(
    db: Session,
    *,
    invoice_id: int,
    amount: Decimal | None,
    business_date: dt.date,
    reason: str = "",
) -> WriteOff:
    """Write off (冲销) an invoice's outstanding receivable.

    Reverses the remaining AR against revenue. If ``amount`` is None the full
    outstanding balance is written off. Cannot exceed the outstanding balance.
    """
    invoice = _lock_invoice(db, invoice_id)
    if invoice.status == InvoiceStatus.VOID:
        raise PaymentError("cannot write off a void invoice")

    outstanding = ledger.invoice_receivable_balance(db, invoice)
    if outstanding <= ZERO:
        raise PaymentError("invoice has no outstanding balance to write off")

    amount = outstanding if amount is None else round_money(to_decimal(amount), invoice.currency)
    if amount <= ZERO:
        raise PaymentError("write-off amount must be positive")
    if amount > outstanding:
        raise PaymentError(
            f"write-off {amount} exceeds outstanding {outstanding} {invoice.currency}"
        )

    write_off = WriteOff(
        invoice_id=invoice.id,
        amount=amount,
        currency=invoice.currency,
        business_date=business_date,
        reason=reason,
    )
    db.add(write_off)
    db.flush()

    entry = ledger.post_entry(
        db,
        entry_type=JournalEntryType.REVERSAL,
        currency=invoice.currency,
        business_date=business_date,
        postings=[
            Posting(account=Account.REVENUE, debit=amount, invoice_id=invoice.id),
            Posting(account=Account.ACCOUNTS_RECEIVABLE, credit=amount, invoice_id=invoice.id),
        ],
        memo=f"Write-off invoice {invoice.number or invoice.id}: {reason}",
        contract_id=invoice.contract_id,
        invoice_id=invoice.id,
    )
    write_off.entry_id = entry.id
    invoice_service.refresh_status_after_payment(db, invoice)
    db.flush()
    return write_off
