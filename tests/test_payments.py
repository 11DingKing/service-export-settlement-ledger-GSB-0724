"""Payments: idempotency, over-collection guard, concurrency, refunds, write-offs."""
import datetime as dt
import threading
from decimal import Decimal

import pytest

from app.models import Contract, ContractStatus, InvoiceStatus
from app.services import invoice as invoice_service
from app.services import ledger
from app.services import payment as payment_service
from app.services.billing import BillLineInput
from app.services.payment import PaymentError


def _issued_invoice(db, price="1000", currency="USD", ccy="USD"):
    c = Contract(code="C", customer="X", currency=currency, status=ContractStatus.ACTIVE,
                 discount_tiers=[])
    db.add(c)
    db.commit()
    inv = invoice_service.create_draft(
        db, contract=c, invoice_currency=ccy, business_date=dt.date(2026, 3, 1),
        lines=[BillLineInput("device", "d", Decimal("1"), Decimal(price))],
    )
    invoice_service.issue(db, inv)
    db.commit()
    return c, inv


def test_duplicate_external_ref_recorded_once(db):
    _, inv = _issued_invoice(db)
    p1, created1 = payment_service.record_payment(
        db, external_ref="TX-1", invoice_id=inv.id, amount=Decimal("400"),
        currency="USD", business_date=dt.date(2026, 3, 2))
    db.commit()
    p2, created2 = payment_service.record_payment(
        db, external_ref="TX-1", invoice_id=inv.id, amount=Decimal("400"),
        currency="USD", business_date=dt.date(2026, 3, 2))
    db.commit()
    assert created1 is True
    assert created2 is False
    assert p1.id == p2.id
    # Only one payment posted -> outstanding reflects a single 400 collection.
    assert ledger.invoice_receivable_balance(db, inv) == Decimal("600.00")


def test_cannot_collect_more_than_outstanding(db):
    _, inv = _issued_invoice(db, price="1000")
    payment_service.record_payment(
        db, external_ref="a", invoice_id=inv.id, amount=Decimal("600"),
        currency="USD", business_date=dt.date(2026, 3, 2))
    db.commit()
    with pytest.raises(PaymentError, match="exceeds outstanding"):
        payment_service.record_payment(
            db, external_ref="b", invoice_id=inv.id, amount=Decimal("500"),
            currency="USD", business_date=dt.date(2026, 3, 3))


def test_full_payment_settles_invoice(db):
    _, inv = _issued_invoice(db, price="1000")
    payment_service.record_payment(
        db, external_ref="a", invoice_id=inv.id, amount=Decimal("1000"),
        currency="USD", business_date=dt.date(2026, 3, 2))
    db.commit()
    assert inv.status == InvoiceStatus.SETTLED
    assert ledger.invoice_receivable_balance(db, inv) == Decimal("0.00")


def test_partial_payment_marks_partially_paid(db):
    _, inv = _issued_invoice(db, price="1000")
    payment_service.record_payment(
        db, external_ref="a", invoice_id=inv.id, amount=Decimal("300"),
        currency="USD", business_date=dt.date(2026, 3, 2))
    db.commit()
    assert inv.status == InvoiceStatus.PARTIALLY_PAID


def test_concurrent_settlement_does_not_overpay(tmp_path):
    """Two threads racing to pay the same invoice must not collect > outstanding.

    Uses a file-based SQLite DB with a busy timeout so the two connections take
    turns on the write lock (mirroring Postgres row locking), proving the guard
    re-reads the outstanding balance under the lock.
    """
    from sqlalchemy import create_engine, event
    from sqlalchemy.orm import sessionmaker

    from app.database import Base

    url = f"sqlite:///{tmp_path/'concurrency.db'}"
    engine = create_engine(url, connect_args={"check_same_thread": False,
                                              "timeout": 30}, future=True)

    @event.listens_for(engine, "connect")
    def _set_busy(dbapi_conn, _rec):  # ensure writers wait rather than fail fast
        dbapi_conn.execute("PRAGMA busy_timeout=30000")

    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)

    setup = Session()
    _, inv = _issued_invoice(setup, price="1000")
    inv_id = inv.id
    setup.close()

    barrier = threading.Barrier(2)
    results: list = []

    def worker(ref: str):
        session = Session()
        try:
            barrier.wait()
            payment_service.record_payment(
                session, external_ref=ref, invoice_id=inv_id, amount=Decimal("700"),
                currency="USD", business_date=dt.date(2026, 3, 2))
            session.commit()
            results.append(("ok", ref))
        except Exception as exc:  # noqa: BLE001
            session.rollback()
            results.append(("err", type(exc).__name__))
        finally:
            session.close()

    t1 = threading.Thread(target=worker, args=("r1",))
    t2 = threading.Thread(target=worker, args=("r2",))
    t1.start(); t2.start()
    t1.join(); t2.join()

    check = Session()
    inv2 = check.get(type(inv), inv_id)
    outstanding = ledger.invoice_receivable_balance(check, inv2)
    check.close()

    # Total collected never exceeds 1000; exactly one 700 payment succeeds
    # (two would total 1400 > 1000).
    assert outstanding >= Decimal("0.00")
    paid = Decimal("1000.00") - outstanding
    assert paid <= Decimal("1000.00")
    oks = [r for r in results if r[0] == "ok"]
    assert len(oks) == 1
    assert outstanding == Decimal("300.00")


def test_refund_restores_receivable_and_nets(db):
    _, inv = _issued_invoice(db, price="1000")
    p, _ = payment_service.record_payment(
        db, external_ref="a", invoice_id=inv.id, amount=Decimal("1000"),
        currency="USD", business_date=dt.date(2026, 3, 2))
    db.commit()
    assert inv.status == InvoiceStatus.SETTLED
    payment_service.refund_payment(
        db, payment_id=p.id, amount=Decimal("400"), business_date=dt.date(2026, 3, 5),
        reason="partial return")
    db.commit()
    # Net collected = 1000 - 400 = 600 -> outstanding back to 400.
    assert ledger.invoice_receivable_balance(db, inv) == Decimal("400.00")
    assert inv.status == InvoiceStatus.PARTIALLY_PAID


def test_refund_cannot_exceed_payment(db):
    _, inv = _issued_invoice(db, price="1000")
    p, _ = payment_service.record_payment(
        db, external_ref="a", invoice_id=inv.id, amount=Decimal("500"),
        currency="USD", business_date=dt.date(2026, 3, 2))
    db.commit()
    with pytest.raises(PaymentError, match="exceeds"):
        payment_service.refund_payment(
            db, payment_id=p.id, amount=Decimal("600"), business_date=dt.date(2026, 3, 5))


def test_write_off_net_amount(db):
    _, inv = _issued_invoice(db, price="1000")
    payment_service.record_payment(
        db, external_ref="a", invoice_id=inv.id, amount=Decimal("300"),
        currency="USD", business_date=dt.date(2026, 3, 2))
    db.commit()
    # Outstanding 700; write off 700 -> settled, and reversal nets revenue down.
    payment_service.write_off_invoice(
        db, invoice_id=inv.id, amount=None, business_date=dt.date(2026, 4, 1),
        reason="uncollectible")
    db.commit()
    assert ledger.invoice_receivable_balance(db, inv) == Decimal("0.00")
    assert inv.status == InvoiceStatus.SETTLED
    assert ledger.is_balanced(db)["balanced"] is True


def test_write_off_cannot_exceed_outstanding(db):
    _, inv = _issued_invoice(db, price="1000")
    db.commit()
    with pytest.raises(PaymentError, match="exceeds outstanding"):
        payment_service.write_off_invoice(
            db, invoice_id=inv.id, amount=Decimal("2000"),
            business_date=dt.date(2026, 4, 1))


def test_cross_currency_payment_applied_via_fx(db, seeded_rates):
    # Invoice in USD, paid in EUR on 2026-01-01 (rate 1.08).
    _, inv = _issued_invoice(db, price="1080", currency="USD", ccy="USD")
    p, _ = payment_service.record_payment(
        db, external_ref="eur1", invoice_id=inv.id, amount=Decimal("1000"),
        currency="EUR", business_date=dt.date(2026, 1, 1))
    db.commit()
    assert p.applied_amount == Decimal("1080.00")
    assert p.fx_rate == Decimal("1.08")
    assert inv.status == InvoiceStatus.SETTLED
