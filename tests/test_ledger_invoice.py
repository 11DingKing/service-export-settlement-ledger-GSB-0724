"""Ledger invariants and invoice lifecycle / illegal transitions."""
import datetime as dt
from decimal import Decimal

import pytest

from app.models import Account, Contract, ContractStatus, InvoiceStatus, JournalEntryType
from app.services import invoice as invoice_service
from app.services import ledger
from app.services.billing import BillLineInput
from app.services.invoice import InvoiceStateError
from app.services.ledger import Posting
from app.services.money import ZERO


def _contract(db):
    c = Contract(code="C", customer="X", currency="USD", status=ContractStatus.ACTIVE,
                 discount_tiers=[])
    db.add(c)
    db.commit()
    return c


def _draft(db, contract, price="1000"):
    return invoice_service.create_draft(
        db,
        contract=contract,
        invoice_currency="USD",
        business_date=dt.date(2026, 3, 1),
        lines=[BillLineInput("device", "d", Decimal("1"), Decimal(price))],
    )


def test_unbalanced_entry_rejected(db):
    with pytest.raises(ValueError, match="unbalanced"):
        ledger.post_entry(
            db,
            entry_type=JournalEntryType.PAYMENT,
            currency="USD",
            business_date=dt.date(2026, 1, 1),
            postings=[Posting(account=Account.CASH, debit=Decimal("100")),
                      Posting(account=Account.ACCOUNTS_RECEIVABLE, credit=Decimal("90"))],
        )


def test_issue_posts_balanced_entry_and_receivable(db):
    c = _contract(db)
    inv = _draft(db, c)
    invoice_service.issue(db, inv)
    db.commit()
    assert inv.status == InvoiceStatus.ISSUED
    assert inv.number is not None
    assert ledger.invoice_receivable_balance(db, inv) == Decimal("1000.00")
    assert ledger.is_balanced(db)["balanced"] is True


def test_cannot_issue_twice(db):
    c = _contract(db)
    inv = _draft(db, c)
    invoice_service.issue(db, inv)
    db.commit()
    with pytest.raises(InvoiceStateError):
        invoice_service.issue(db, inv)


def test_cannot_void_after_payment(db):
    from app.services import payment as payment_service

    c = _contract(db)
    inv = _draft(db, c)
    invoice_service.issue(db, inv)
    db.commit()
    payment_service.record_payment(
        db, external_ref="p1", invoice_id=inv.id, amount=Decimal("500"),
        currency="USD", business_date=dt.date(2026, 3, 2),
    )
    db.commit()
    with pytest.raises(InvoiceStateError):
        invoice_service.void(db, inv)


def test_void_draft_is_allowed(db):
    c = _contract(db)
    inv = _draft(db, c)
    invoice_service.void(db, inv)
    db.commit()
    assert inv.status == InvoiceStatus.VOID


def test_balances_from_aggregation_not_stored(db):
    c = _contract(db)
    inv = _draft(db, c)
    invoice_service.issue(db, inv)
    db.commit()
    # Trial balance AR should equal the invoice receivable.
    tb = {(r["account"], r["currency"]): r for r in ledger.trial_balance(db)}
    assert tb[(Account.ACCOUNTS_RECEIVABLE.value, "USD")]["balance"] == Decimal("1000.00")
