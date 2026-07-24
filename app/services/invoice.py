"""Invoice lifecycle and issuing.

State machine (enforced here):
    draft -> issued -> partially_paid -> settled
    draft -> void
    issued -> void            (only when nothing collected)
    partially_paid/settled    -> NOT void (must refund or write-off instead)

Issuing an invoice posts the receivable/revenue journal entry. Amounts are
derived by the billing service; the invoice never stores a mutable balance —
outstanding is always aggregated from journal lines.
"""
from __future__ import annotations

import datetime as dt
from decimal import Decimal

from sqlalchemy.orm import Session

from app.models import (
    Account,
    Contract,
    Invoice,
    InvoiceLine,
    InvoiceStatus,
    JournalEntryType,
    LineType,
    MilestoneStatus,
    Milestone,
)
from app.services import ledger
from app.services.billing import BillLineInput, compute_billing
from app.services.ledger import Posting
from app.services.money import ZERO, round_money, to_decimal

# Allowed manual transitions from -> set(to). Payment-driven transitions
# (issued->partially_paid->settled) are handled inside the payment service.
_ALLOWED = {
    InvoiceStatus.DRAFT: {InvoiceStatus.ISSUED, InvoiceStatus.VOID},
    InvoiceStatus.ISSUED: {InvoiceStatus.PARTIALLY_PAID, InvoiceStatus.SETTLED, InvoiceStatus.VOID},
    InvoiceStatus.PARTIALLY_PAID: {InvoiceStatus.SETTLED},
    InvoiceStatus.SETTLED: set(),
    InvoiceStatus.VOID: set(),
}


class InvoiceStateError(ValueError):
    """Raised on an illegal invoice state transition."""


def _next_invoice_number(db: Session) -> str:
    year = dt.date.today().year
    count = db.query(Invoice).filter(Invoice.number.isnot(None)).count()
    return f"INV-{year}-{count + 1:05d}"


def create_draft(
    db: Session,
    *,
    contract: Contract,
    invoice_currency: str,
    business_date: dt.date,
    lines: list[BillLineInput],
    milestone_id: int | None = None,
    penalty_rate: Decimal | None = None,
) -> Invoice:
    """Create a draft invoice with priced lines (no journal posting yet)."""
    rate = penalty_rate
    if rate is None:
        rate = ZERO
        if milestone_id is not None:
            milestone = db.get(Milestone, milestone_id)
            if milestone is not None:
                rate = to_decimal(milestone.sla_penalty_rate)

    result = compute_billing(
        db,
        contract=contract,
        invoice_currency=invoice_currency,
        business_date=business_date,
        lines=lines,
        penalty_rate=rate,
    )

    invoice = Invoice(
        contract_id=contract.id,
        milestone_id=milestone_id,
        currency=result.currency,
        status=InvoiceStatus.DRAFT,
        business_date=business_date,
        fx_version=result.fx_version,
        fx_rate=result.fx_rate,
        gross_amount=result.gross_amount,
        discount_amount=result.discount_amount,
        penalty_amount=result.penalty_amount,
        net_amount=result.net_amount,
        rounding_residual=result.rounding_residual,
    )
    for cl in result.lines:
        invoice.lines.append(
            InvoiceLine(
                line_type=LineType(cl.line_type),
                description=cl.description,
                quantity=cl.quantity,
                unit_price=cl.unit_price,
                amount_unrounded=cl.amount_unrounded,
                gross=cl.gross,
                discount=cl.discount,
                penalty=cl.penalty,
                net=cl.net,
            )
        )
    db.add(invoice)
    db.flush()
    return invoice


def issue(db: Session, invoice: Invoice) -> Invoice:
    """Transition draft -> issued and post the receivable journal entry.

    Debit AR (net). Credit Revenue (gross), debit Discount and SLA penalty
    (contra-revenue). Any per-line rounding residual is posted to FX_ROUNDING so
    the entry balances and the residual is recorded distinctly.
    """
    _require_transition(invoice, InvoiceStatus.ISSUED)

    net = to_decimal(invoice.net_amount)
    gross = to_decimal(invoice.gross_amount)
    discount = to_decimal(invoice.discount_amount)
    penalty = to_decimal(invoice.penalty_amount)
    residual = to_decimal(invoice.rounding_residual)
    ccy = invoice.currency

    postings = [
        Posting(account=Account.ACCOUNTS_RECEIVABLE, debit=net, invoice_id=invoice.id),
        Posting(account=Account.REVENUE, credit=gross, invoice_id=invoice.id),
    ]
    if discount > ZERO:
        postings.append(Posting(account=Account.DISCOUNT, debit=discount, invoice_id=invoice.id))
    if penalty > ZERO:
        postings.append(Posting(account=Account.SLA_PENALTY, debit=penalty, invoice_id=invoice.id))
    # Balance the entry accounting for the rounding residual.
    # net should equal gross - discount - penalty; residual captures line rounding.
    imbalance = round_money((gross - discount - penalty) - net, ccy)
    if imbalance != ZERO:
        if imbalance > ZERO:
            # revenue side larger -> debit FX_ROUNDING to balance
            postings.append(Posting(account=Account.FX_ROUNDING, debit=imbalance, invoice_id=invoice.id))
        else:
            postings.append(Posting(account=Account.FX_ROUNDING, credit=-imbalance, invoice_id=invoice.id))

    ledger.post_entry(
        db,
        entry_type=JournalEntryType.INVOICE_ISSUE,
        currency=ccy,
        business_date=invoice.business_date,
        postings=postings,
        memo=f"Issue invoice for contract {invoice.contract_id}",
        contract_id=invoice.contract_id,
        invoice_id=invoice.id,
    )

    invoice.status = InvoiceStatus.ISSUED
    invoice.issued_at = dt.datetime.now(dt.timezone.utc)
    if invoice.number is None:
        invoice.number = _next_invoice_number(db)
    if invoice.milestone_id is not None:
        milestone = db.get(Milestone, invoice.milestone_id)
        if milestone is not None:
            milestone.status = MilestoneStatus.BILLED
    db.flush()
    return invoice


def void(db: Session, invoice: Invoice) -> Invoice:
    """Void an invoice. Forbidden once anything has been collected."""
    if invoice.status in (InvoiceStatus.PARTIALLY_PAID, InvoiceStatus.SETTLED):
        raise InvoiceStateError(
            "cannot void an invoice with collected payments; refund or write-off instead"
        )
    # A draft has no postings yet; only an issued invoice could carry collections.
    if invoice.status == InvoiceStatus.ISSUED and ledger.invoice_paid_amount(db, invoice) > ZERO:
        raise InvoiceStateError("cannot void an invoice with collected payments")
    _require_transition(invoice, InvoiceStatus.VOID)

    # If already issued, reverse the receivable so balances net to zero.
    if invoice.status == InvoiceStatus.ISSUED:
        outstanding = ledger.invoice_receivable_balance(db, invoice)
        if outstanding != ZERO:
            postings = [
                Posting(account=Account.ACCOUNTS_RECEIVABLE, credit=outstanding, invoice_id=invoice.id),
                Posting(account=Account.REVENUE, debit=outstanding, invoice_id=invoice.id),
            ]
            ledger.post_entry(
                db,
                entry_type=JournalEntryType.REVERSAL,
                currency=invoice.currency,
                business_date=invoice.business_date,
                postings=postings,
                memo=f"Void invoice {invoice.number or invoice.id}",
                contract_id=invoice.contract_id,
                invoice_id=invoice.id,
            )
    invoice.status = InvoiceStatus.VOID
    db.flush()
    return invoice


def refresh_status_after_payment(db: Session, invoice: Invoice) -> None:
    """Recompute invoice status from the outstanding receivable."""
    outstanding = ledger.invoice_receivable_balance(db, invoice)
    if outstanding <= ZERO:
        invoice.status = InvoiceStatus.SETTLED
    elif outstanding < to_decimal(invoice.net_amount):
        invoice.status = InvoiceStatus.PARTIALLY_PAID
    else:
        invoice.status = InvoiceStatus.ISSUED
    db.flush()


def _require_transition(invoice: Invoice, target: InvoiceStatus) -> None:
    if target not in _ALLOWED.get(invoice.status, set()):
        raise InvoiceStateError(
            f"illegal transition {invoice.status.value} -> {target.value}"
        )
