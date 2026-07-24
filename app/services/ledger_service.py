from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Iterable, Optional

from sqlalchemy import select, func
from sqlalchemy.orm import Session

from app.decimal_utils import D0, to_decimal, quantize_money
from app.models import JournalEntry, JournalLine, Invoice
from app.constants import AccountCode


class LedgerError(Exception):
    pass


@dataclass
class LineSpec:
    account: str
    debit_native: Decimal = D0
    credit_native: Decimal = D0
    debit_func: Decimal = D0
    credit_func: Decimal = D0
    invoice_id: Optional[int] = None
    payment_id: Optional[int] = None
    currency: Optional[str] = None  # defaults to the entry's currency


def _next_ref(db: Session, prefix: str) -> str:
    max_id = db.scalar(select(func.coalesce(func.max(JournalEntry.id), 0))) or 0
    return f"{prefix}-{max_id + 1:08d}"


def create_entry(
    db: Session,
    *,
    event_type: str,
    event_id: int,
    event_date: date,
    currency: str,
    contract_id: Optional[int],
    memo: str,
    lines: Iterable[LineSpec],
    fx_version: Optional[int] = None,
) -> JournalEntry:
    """Create a balanced, immutable journal entry.

    For each LineSpec, native and functional amounts must be supplied; the method
    verifies that total debits equal total credits in BOTH native and functional.
    """
    entry = JournalEntry(
        entry_no=_next_ref(db, "JE"),
        event_type=event_type,
        event_id=event_id,
        event_date=event_date,
        currency=currency.upper(),
        contract_id=contract_id,
        memo=memo,
    )
    db.add(entry)
    db.flush()

    native_ccys: dict[str, dict[str, Decimal]] = {}
    total_dr_f = D0
    total_cr_f = D0
    line_currency_default = currency.upper()
    for ln in lines:
        dr_n = to_decimal(ln.debit_native)
        cr_n = to_decimal(ln.credit_native)
        dr_f = to_decimal(ln.debit_func)
        cr_f = to_decimal(ln.credit_func)
        if dr_n < D0 or cr_n < D0 or dr_f < D0 or cr_f < D0:
            raise LedgerError("Negative amounts are not allowed on journal lines")
        if dr_n == D0 and cr_n == D0 and dr_f == D0 and cr_f == D0:
            continue
        if (dr_n != D0 and cr_n != D0) or (dr_f != D0 and cr_f != D0):
            raise LedgerError("A journal line cannot carry both debit and credit")
        line_ccy = (ln.currency or line_currency_default).upper()
        bucket = native_ccys.setdefault(line_ccy, {"dr": D0, "cr": D0})
        bucket["dr"] += dr_n
        bucket["cr"] += cr_n
        db.add(JournalLine(
            entry_id=entry.id,
            account_code=ln.account,
            debit_native=dr_n,
            credit_native=cr_n,
            currency=line_ccy,
            debit_func=dr_f,
            credit_func=cr_f,
            fx_version_used=fx_version,
            invoice_id=ln.invoice_id,
            payment_id=ln.payment_id,
        ))
        total_dr_f += dr_f
        total_cr_f += cr_f

    # Functional currency MUST always balance.
    if total_dr_f != total_cr_f:
        db.rollback()
        raise LedgerError(
            f"Journal entry not balanced (functional): dr={total_dr_f} cr={total_cr_f}"
        )
    # If the entry is single-currency, native must balance too. For multi-currency
    # entries (e.g. cross-currency payments), per-currency net flows are allowed
    # and the difference is settled through FX in functional currency.
    if len(native_ccys) == 1:
        for ccy, b in native_ccys.items():
            if b["dr"] != b["cr"]:
                db.rollback()
                raise LedgerError(
                    f"Journal entry not balanced (native {ccy}): dr={b['dr']} cr={b['cr']}"
                )
    db.flush()
    return entry


def invoice_outstanding(db: Session, invoice_id: int, invoice_ccy: str) -> Decimal:
    """Net AR balance still owed by the customer (debit - credit) for an invoice.

    AR debits come from invoice issuance and refunds (AR re-opened); AR credits
    come from payments and write-offs. The balance is derived purely from the
    immutable ledger -- nothing mutates the invoice row directly.
    """
    stmt = (
        select(
            func.coalesce(func.sum(JournalLine.debit_native), D0),
            func.coalesce(func.sum(JournalLine.credit_native), D0),
        )
        .select_from(JournalLine)
        .join(JournalEntry, JournalEntry.id == JournalLine.entry_id)
        .where(
            JournalLine.account_code == AccountCode.AR,
            JournalLine.invoice_id == invoice_id,
            JournalLine.currency == invoice_ccy.upper(),
        )
    )
    dr, cr = db.execute(stmt).one()
    return to_decimal(dr) - to_decimal(cr)


def invoice_paid_total(db: Session, invoice: Invoice) -> Decimal:
    """Amount already settled against the invoice = total - outstanding."""
    outstanding = invoice_outstanding(db, invoice.id, invoice.invoice_ccy)
    total = to_decimal(invoice.total_amount)
    paid = total - outstanding
    if paid < D0:
        paid = D0
    return quantize_money(paid, invoice.invoice_ccy)


def recompute_invoice_paid(db: Session, invoice: Invoice) -> Decimal:
    paid = invoice_paid_total(db, invoice)
    invoice.paid_amount = paid
    return paid


def trial_balance(db: Session, as_of: Optional[date] = None) -> list[dict]:
    """Return per-account totals (functional currency) summed from the immutable ledger."""
    from collections import defaultdict
    stmt = select(JournalLine.account_code, JournalLine.debit_func, JournalLine.credit_func)
    stmt = stmt.join(JournalEntry, JournalEntry.id == JournalLine.entry_id)
    if as_of is not None:
        stmt = stmt.where(JournalEntry.event_date <= as_of)
    rows = db.execute(stmt).all()
    totals: dict[str, dict] = defaultdict(lambda: {"debit": D0, "credit": D0})
    for acct, dr, cr in rows:
        totals[acct]["debit"] += to_decimal(dr)
        totals[acct]["credit"] += to_decimal(cr)
    result = []
    for acct, v in sorted(totals.items()):
        bal = v["debit"] - v["credit"]
        result.append({
            "account_code": acct,
            "debit": v["debit"],
            "credit": v["credit"],
            "balance": bal,
        })
    return result
