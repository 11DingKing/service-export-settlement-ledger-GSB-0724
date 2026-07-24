import threading
import pytest
from datetime import date
from decimal import Decimal

from app.schemas.contract import (
    ContractCreate,
    LineItemCreate,
    MilestoneCreate,
)
from app.schemas.invoice import InvoiceCreateFromMilestone
from app.schemas.payment import PaymentCreate
from app.services.contract_service import activate_contract, achieve_milestone, create_contract
from app.services.decimal_utils import D, round_money
from app.services.invoice_service import create_invoice_from_milestones, issue_invoice
from app.services.payment_service import DuplicatePaymentError, receive_payment
from app.models.invoice import InvoiceStatus
from app.models.contract import LineItemType


def _setup_contract_and_invoice(db_session_factory):
    from app.database import SessionLocal
    db = db_session_factory()
    try:
        data = ContractCreate(
            contract_number="CTR-CONCURRENT",
            customer_name="Concurrent Test Ltd",
            contract_date=date(2026, 1, 15),
            currency="USD",
            line_items=[
                LineItemCreate(
                    line_type=LineItemType.EQUIPMENT,
                    description="Hardware",
                    unit_price=D("100000"),
                    quantity=D("1"),
                ),
            ],
            milestones=[
                MilestoneCreate(
                    name="M1",
                    due_date=date(2026, 3, 1),
                    amount=D("100000"),
                ),
            ],
        )
        contract = create_contract(db, data)
        activate_contract(db, contract.id)
        achieve_milestone(db, contract.milestones[0].id, date(2026, 3, 15))
        inv = create_invoice_from_milestones(
            db,
            InvoiceCreateFromMilestone(
                milestone_ids=[contract.milestones[0].id],
                invoice_date=date(2026, 3, 20),
                due_date=date(2026, 4, 20),
                currency="USD",
            ),
        )
        issue_invoice(db, inv.id)
        db.commit()
        return inv.id, contract.id
    finally:
        db.close()


class TestConcurrency:
    def test_concurrent_payments_do_not_exceed_unpaid(self, db_session):
        from app.database import engine
        from sqlalchemy.orm import sessionmaker
        SessionFactory = sessionmaker(bind=engine)

        inv_id, contract_id = _setup_contract_and_invoice(SessionFactory)

        errors = []
        results = []
        lock = threading.Lock()

        def pay(txn_id, amount):
            db = SessionFactory()
            try:
                try:
                    pmt = receive_payment(
                        db,
                        PaymentCreate(
                            external_transaction_id=txn_id,
                            contract_id=contract_id,
                            payment_date=date(2026, 4, 10),
                            currency="USD",
                            amount=D(amount),
                            payer="Concurrent",
                            invoice_ids=[inv_id],
                        ),
                    )
                    db.commit()
                    with lock:
                        results.append(("success", str(pmt.amount)))
                except Exception as e:
                    db.rollback()
                    with lock:
                        errors.append(str(e))
            finally:
                db.close()

        t1 = threading.Thread(target=pay, args=("TXN-CONC-1", "60000"))
        t2 = threading.Thread(target=pay, args=("TXN-CONC-2", "60000"))
        t1.start()
        t2.start()
        t1.join()
        t2.join()

        db = SessionFactory()
        try:
            from app.models.invoice import Invoice
            inv = db.get(Invoice, inv_id)
            total_paid = D(inv.paid_amount)
            total_invoice = D(inv.total_amount)
            assert total_paid <= total_invoice, (
                f"Paid {total_paid} exceeds invoice total {total_invoice}"
            )
        finally:
            db.close()

    def test_duplicate_transaction_idempotent(self, db_session):
        from app.database import SessionLocal
        contract = create_contract(
            db_session,
            ContractCreate(
                contract_number="CTR-IDEMP",
                customer_name="Idempotent Test",
                contract_date=date(2026, 1, 15),
                currency="USD",
                line_items=[
                    LineItemCreate(
                        line_type=LineItemType.EQUIPMENT,
                        description="HW",
                        unit_price=D("1000"),
                        quantity=D("1"),
                    ),
                ],
                milestones=[
                    MilestoneCreate(
                        name="M1",
                        due_date=date(2026, 3, 1),
                        amount=D("1000"),
                    ),
                ],
            ),
        )
        activate_contract(db_session, contract.id)
        achieve_milestone(db_session, contract.milestones[0].id, date(2026, 3, 15))
        inv = create_invoice_from_milestones(
            db_session,
            InvoiceCreateFromMilestone(
                milestone_ids=[contract.milestones[0].id],
                invoice_date=date(2026, 3, 20),
                due_date=date(2026, 4, 20),
                currency="USD",
            ),
        )
        issue_invoice(db_session, inv.id)
        db_session.flush()

        receive_payment(
            db_session,
            PaymentCreate(
                external_transaction_id="TXN-IDEMP-001",
                contract_id=contract.id,
                payment_date=date(2026, 4, 10),
                currency="USD",
                amount=D("500"),
                payer="Test",
                invoice_ids=[inv.id],
            ),
        )
        db_session.flush()

        with pytest.raises(DuplicatePaymentError):
            receive_payment(
                db_session,
                PaymentCreate(
                    external_transaction_id="TXN-IDEMP-001",
                    contract_id=contract.id,
                    payment_date=date(2026, 4, 10),
                    currency="USD",
                    amount=D("500"),
                    payer="Test",
                    invoice_ids=[inv.id],
                ),
            )
