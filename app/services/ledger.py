"""Double-entry ledger service.

Every financial event (invoice issue, payment, prepayment, refund, reversal)
records an immutable :class:`JournalEntry` with balanced debit/credit
:class:`JournalLine` rows. Balances are always derived by aggregating journal
lines — never by mutating a stored balance column.
"""
from __future__ import annotations

import datetime as dt
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Account, Invoice, JournalEntry, JournalLine, JournalEntryType
from app.services.money import ZERO, round_money, to_decimal

# Accounts whose natural balance is on the debit side.
_DEBIT_NORMAL = {
    Account.ACCOUNTS_RECEIVABLE,
    Account.CASH,
    Account.DISCOUNT,
    Account.SLA_PENALTY,
    Account.FX_ROUNDING,
}


@dataclass
class Posting:
    account: Account
    debit: Decimal = ZERO
    credit: Decimal = ZERO
    invoice_id: int | None = None


def post_entry(
    db: Session,
    *,
    entry_type: JournalEntryType,
    currency: str,
    business_date: dt.date,
    postings: Sequence[Posting],
    memo: str = "",
    contract_id: int | None = None,
    invoice_id: int | None = None,
) -> JournalEntry:
    """Create a balanced, immutable journal entry.

    Raises ``ValueError`` if total debits != total credits (after rounding to the
    entry currency scale). The entry is flushed so its id is available.
    """
    total_debit = ZERO
    total_credit = ZERO
    for p in postings:
        debit = round_money(to_decimal(p.debit), currency)
        credit = round_money(to_decimal(p.credit), currency)
        if debit < ZERO or credit < ZERO:
            raise ValueError("journal line debit/credit must be non-negative")
        if debit > ZERO and credit > ZERO:
            raise ValueError("a journal line cannot be both a debit and a credit")
        total_debit += debit
        total_credit += credit

    if round_money(total_debit, currency) != round_money(total_credit, currency):
        raise ValueError(
            f"unbalanced entry: debit {total_debit} != credit {total_credit}"
        )

    entry = JournalEntry(
        entry_type=entry_type,
        currency=currency,
        business_date=business_date,
        memo=memo,
        contract_id=contract_id,
        invoice_id=invoice_id,
    )
    for p in postings:
        entry.lines.append(
            JournalLine(
                account=p.account,
                debit=round_money(to_decimal(p.debit), currency),
                credit=round_money(to_decimal(p.credit), currency),
                currency=currency,
                invoice_id=p.invoice_id if p.invoice_id is not None else invoice_id,
            )
        )
    db.add(entry)
    db.flush()
    return entry


def invoice_receivable_balance(db: Session, invoice: Invoice) -> Decimal:
    """Outstanding receivable for an invoice = sum(AR debit - AR credit).

    This is the single source of truth for how much is still owed. A positive
    value means the customer still owes money on this invoice.
    """
    stmt = (
        select(
            func.coalesce(func.sum(JournalLine.debit), 0),
            func.coalesce(func.sum(JournalLine.credit), 0),
        )
        .where(
            JournalLine.account == Account.ACCOUNTS_RECEIVABLE,
            JournalLine.invoice_id == invoice.id,
        )
    )
    debit, credit = db.execute(stmt).one()
    return round_money(to_decimal(debit) - to_decimal(credit), invoice.currency)


def invoice_paid_amount(db: Session, invoice: Invoice) -> Decimal:
    """Amount collected against an invoice = net AR credits from payments/refunds.

    Equal to net_amount - outstanding_receivable for a fully-issued invoice.
    """
    outstanding = invoice_receivable_balance(db, invoice)
    return round_money(to_decimal(invoice.net_amount) - outstanding, invoice.currency)


def trial_balance(db: Session) -> list[dict]:
    """Aggregate all journal lines per (account, currency)."""
    stmt = (
        select(
            JournalLine.account,
            JournalLine.currency,
            func.coalesce(func.sum(JournalLine.debit), 0),
            func.coalesce(func.sum(JournalLine.credit), 0),
        )
        .group_by(JournalLine.account, JournalLine.currency)
        .order_by(JournalLine.currency, JournalLine.account)
    )
    rows = []
    for account, currency, debit, credit in db.execute(stmt).all():
        debit = to_decimal(debit)
        credit = to_decimal(credit)
        if account in _DEBIT_NORMAL:
            balance = debit - credit
        else:
            balance = credit - debit
        rows.append(
            {
                "account": account.value,
                "currency": currency,
                "debit": round_money(debit, currency),
                "credit": round_money(credit, currency),
                "balance": round_money(balance, currency),
            }
        )
    return rows


def is_balanced(db: Session) -> dict:
    """Global check that total debits equal total credits per currency."""
    stmt = (
        select(
            JournalLine.currency,
            func.coalesce(func.sum(JournalLine.debit), 0),
            func.coalesce(func.sum(JournalLine.credit), 0),
        )
        .group_by(JournalLine.currency)
    )
    per_currency = []
    balanced = True
    for currency, debit, credit in db.execute(stmt).all():
        d = round_money(to_decimal(debit), currency)
        c = round_money(to_decimal(credit), currency)
        ok = d == c
        balanced = balanced and ok
        per_currency.append(
            {"currency": currency, "debit": d, "credit": c, "balanced": ok}
        )
    return {"balanced": balanced, "by_currency": per_currency}
