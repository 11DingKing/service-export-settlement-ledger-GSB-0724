from __future__ import annotations

import threading
from decimal import Decimal as D

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.services import payment_service
from app import schemas
from app.models import Invoice
from app.services.ledger_service import invoice_paid_total
from tests.conftest import make_contract, make_charge, make_invoice, require_db, TEST_DB_URL


@require_db
def test_concurrent_writeoffs_never_exceed_unpaid(client):
    """Two concurrent payments against the same invoice must not overpay it.

    Each thread tries to allocate 700 USD to a 1000 USD invoice. The FOR UPDATE
    row lock forces serialization: one succeeds, the other is rejected because
    after the first commit the outstanding is only 300.
    """
    cid = make_contract(client)
    lid = make_charge(client, cid, qty=1, price="1000")
    inv = make_invoice(client, cid, [lid])
    iid = inv["id"]

    engine = create_engine(TEST_DB_URL, pool_pre_ping=True, future=True)
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)

    results: dict[str, object] = {}
    errors: dict[str, str] = {}
    barrier = threading.Barrier(2)

    def worker(name: str, amount: str):
        barrier.wait()
        s = Session()
        try:
            p = payment_service.create_payment(s, schemas.PaymentCreate(
                external_txn_id=f"CONC-{name}",
                contract_id=cid,
                payment_ccy="USD",
                amount=D(amount),
                payment_date="2026-03-15",
                allocations=[schemas.AllocationIn(invoice_id=iid, amount_invoice_ccy=D(amount))],
            ))
            s.commit()
            results[name] = p.id
        except Exception as e:
            s.rollback()
            errors[name] = str(e)
        finally:
            s.close()

    t1 = threading.Thread(target=worker, args=("A", "700"))
    t2 = threading.Thread(target=worker, args=("B", "700"))
    t1.start(); t2.start()
    t1.join(); t2.join()

    # Exactly one succeeds, the other is rejected.
    assert len(results) == 1, f"expected exactly one success, got results={results}, errors={errors}"
    assert len(errors) == 1

    # The ledger MUST show paid <= total (1000); never over.
    s = Session()
    try:
        inv_obj = s.get(Invoice, iid)
        paid = invoice_paid_total(s, inv_obj)
        assert paid <= D("1000.00"), f"overpaid! paid={paid}"
        assert paid == D("700.00"), f"expected 700 paid, got {paid}"
    finally:
        s.close()
    engine.dispose()


@require_db
def test_concurrent_auto_allocation_caps_at_outstanding(client):
    """Both payments without explicit allocation attempt to settle the same invoice.

    Total paid must still equal exactly 1000.00 (one settles, the other allocates
    nothing / becomes unapplied).
    """
    cid = make_contract(client)
    lid = make_charge(client, cid, qty=1, price="1000")
    inv = make_invoice(client, cid, [lid])
    iid = inv["id"]

    engine = create_engine(TEST_DB_URL, pool_pre_ping=True, future=True)
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
    errors: dict[str, str] = {}
    barrier = threading.Barrier(2)

    def worker(name: str):
        barrier.wait()
        s = Session()
        try:
            payment_service.create_payment(s, schemas.PaymentCreate(
                external_txn_id=f"AUTO-{name}",
                contract_id=cid,
                payment_ccy="USD",
                amount=D("1000"),
                payment_date="2026-03-15",
                allocations=[],  # FIFO auto-allocate
            ))
            s.commit()
        except Exception as e:
            s.rollback()
            errors[name] = str(e)
        finally:
            s.close()

    t1 = threading.Thread(target=worker, args=("A",))
    t2 = threading.Thread(target=worker, args=("B",))
    t1.start(); t2.start()
    t1.join(); t2.join()

    s = Session()
    try:
        inv_obj = s.get(Invoice, iid)
        paid = invoice_paid_total(s, inv_obj)
        assert paid == D("1000.00"), f"expected exactly 1000 paid, got {paid}, errors={errors}"
    finally:
        s.close()
    engine.dispose()
