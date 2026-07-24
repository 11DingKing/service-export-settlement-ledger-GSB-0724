import pytest
from datetime import date
from decimal import Decimal

from app.models.accounting import AccountingEntry
from app.models.contract import (
    Contract,
    ContractLineItem,
    ContractStatus,
    LineItemType,
    Milestone,
    MilestoneStatus,
)
from app.models.invoice import Invoice, InvoiceLine, InvoiceStatus
from app.services.accounting import get_trial_balance
from app.services.contract_service import activate_contract, achieve_milestone, create_contract
from app.services.decimal_utils import D, round_money
from app.services.invoice_service import (
    InvalidInvoiceStatusError,
    create_invoice_from_milestones,
    issue_invoice,
    void_invoice,
)
from app.services.payment_service import (
    DuplicatePaymentError,
    InvalidPaymentStateError,
    PaymentExceedsUnpaidError,
    create_refund,
    create_write_off,
    receive_payment,
)
from app.schemas.contract import (
    ContractCreate,
    LineItemCreate,
    MilestoneCreate,
    MilestoneAchieve,
    DiscountTierCreate,
    SLAPenaltyRuleCreate,
)
from app.schemas.invoice import InvoiceCreateFromMilestone
from app.schemas.payment import PaymentCreate
from app.schemas.refund_writeoff import RefundCreate, WriteOffCreate


def _make_contract(db_session):
    data = ContractCreate(
        contract_number="CTR-2026-001",
        customer_name="Acme Overseas Ltd",
        contract_date=date(2026, 1, 15),
        currency="USD",
        line_items=[
            LineItemCreate(
                line_type=LineItemType.EQUIPMENT,
                description="Server Hardware",
                unit_price=D("50000"),
                quantity=D("1"),
            ),
            LineItemCreate(
                line_type=LineItemType.SOFTWARE_LICENSE,
                description="Platform License",
                unit_price=D("10000"),
                quantity=D("2"),
            ),
            LineItemCreate(
                line_type=LineItemType.TRAINING,
                description="Onsite Training",
                unit_price=D("5000"),
                quantity=D("2"),
            ),
        ],
        milestones=[
            MilestoneCreate(
                name="Equipment Delivery",
                description="Hardware delivered and accepted",
                due_date=date(2026, 3, 1),
                amount=D("50000"),
                billing_percentage=D("50"),
            ),
            MilestoneCreate(
                name="Go-Live",
                description="System live and operational",
                due_date=date(2026, 6, 1),
                amount=D("50000"),
                billing_percentage=D("50"),
            ),
        ],
        discount_tiers=[
            DiscountTierCreate(lower_bound=D("0"), upper_bound=D("50000"), discount_percentage=D("0")),
            DiscountTierCreate(lower_bound=D("50000"), upper_bound=None, discount_percentage=D("5")),
        ],
        sla_penalty_rules=[
            SLAPenaltyRuleCreate(
                metric_name="uptime_percent",
                threshold=D("99.9"),
                penalty_type="percentage",
                penalty_value=D("2"),
            )
        ],
    )
    contract = create_contract(db_session, data)
    activate_contract(db_session, contract.id)
    db_session.flush()
    return contract


def _achieve_and_invoice(db_session, contract_id, milestone_id, inv_ccy="USD"):
    achieve_milestone(db_session, milestone_id, date(2026, 3, 15))
    inv = create_invoice_from_milestones(
        db_session,
        InvoiceCreateFromMilestone(
            milestone_ids=[milestone_id],
            invoice_date=date(2026, 3, 20),
            due_date=date(2026, 4, 20),
            currency=inv_ccy,
        ),
    )
    issue_invoice(db_session, inv.id)
    db_session.flush()
    return inv


class TestPayments:
    def test_full_payment_settles_invoice(self, db_session):
        contract = _make_contract(db_session)
        ms = contract.milestones[0]
        inv = _achieve_and_invoice(db_session, contract.id, ms.id)

        payment = receive_payment(
            db_session,
            PaymentCreate(
                external_transaction_id="TXN-001",
                contract_id=contract.id,
                payment_date=date(2026, 4, 10),
                currency="USD",
                amount=inv.total_amount,
                payer="Acme Overseas Ltd",
                invoice_ids=[inv.id],
            ),
        )
        db_session.flush()

        assert payment.payment_number.startswith("PMT-")
        db_session.refresh(inv)
        assert inv.status == InvoiceStatus.SETTLED
        assert inv.paid_amount == inv.total_amount

    def test_partial_payment_sets_partial_status(self, db_session):
        contract = _make_contract(db_session)
        ms = contract.milestones[0]
        inv = _achieve_and_invoice(db_session, contract.id, ms.id)

        half = D(inv.total_amount) / D("2")
        receive_payment(
            db_session,
            PaymentCreate(
                external_transaction_id="TXN-002",
                contract_id=contract.id,
                payment_date=date(2026, 4, 10),
                currency="USD",
                amount=half,
                payer="Acme Overseas Ltd",
                invoice_ids=[inv.id],
            ),
        )
        db_session.flush()
        db_session.refresh(inv)
        assert inv.status == InvoiceStatus.PARTIAL_PAID

    def test_duplicate_payment_raises_conflict(self, db_session):
        contract = _make_contract(db_session)
        ms = contract.milestones[0]
        inv = _achieve_and_invoice(db_session, contract.id, ms.id)

        receive_payment(
            db_session,
            PaymentCreate(
                external_transaction_id="TXN-DUP",
                contract_id=contract.id,
                payment_date=date(2026, 4, 10),
                currency="USD",
                amount=D("100"),
                payer="Acme",
                invoice_ids=[inv.id],
            ),
        )
        db_session.flush()

        with pytest.raises(DuplicatePaymentError):
            receive_payment(
                db_session,
                PaymentCreate(
                    external_transaction_id="TXN-DUP",
                    contract_id=contract.id,
                    payment_date=date(2026, 4, 11),
                    currency="USD",
                    amount=D("200"),
                    payer="Acme",
                    invoice_ids=[inv.id],
                ),
            )

    def test_payment_different_currency(self, db_session):
        contract = _make_contract(db_session)
        ms = contract.milestones[0]
        inv = _achieve_and_invoice(db_session, contract.id, ms.id, inv_ccy="CNY")

        usd_amount = D(inv.total_amount) / D("7.24")
        usd_amount = round_money(usd_amount)
        payment = receive_payment(
            db_session,
            PaymentCreate(
                external_transaction_id="TXN-FX-001",
                contract_id=contract.id,
                payment_date=date(2026, 4, 10),
                currency="USD",
                amount=usd_amount,
                payer="Acme Overseas Ltd",
                invoice_ids=[inv.id],
            ),
        )
        db_session.flush()
        db_session.refresh(inv)
        assert inv.status == InvoiceStatus.SETTLED

    def test_cannot_pay_voided_invoice(self, db_session):
        contract = _make_contract(db_session)
        ms = contract.milestones[0]
        inv = create_invoice_from_milestones(
            db_session,
            InvoiceCreateFromMilestone(
                milestone_ids=[ms.id],
                invoice_date=date(2026, 3, 20),
                due_date=date(2026, 4, 20),
                currency="USD",
            ),
        )
        void_invoice(db_session, inv.id)
        db_session.flush()

        with pytest.raises(InvalidPaymentStateError):
            receive_payment(
                db_session,
                PaymentCreate(
                    external_transaction_id="TXN-BAD",
                    contract_id=contract.id,
                    payment_date=date(2026, 4, 10),
                    currency="USD",
                    amount=D("100"),
                    payer="Acme",
                    invoice_ids=[inv.id],
                ),
            )

    def test_accounting_entries_balanced_after_payment(self, db_session):
        contract = _make_contract(db_session)
        ms = contract.milestones[0]
        inv = _achieve_and_invoice(db_session, contract.id, ms.id)

        receive_payment(
            db_session,
            PaymentCreate(
                external_transaction_id="TXN-BAL",
                contract_id=contract.id,
                payment_date=date(2026, 4, 10),
                currency="USD",
                amount=inv.total_amount,
                payer="Acme",
                invoice_ids=[inv.id],
            ),
        )
        db_session.flush()

        tb = get_trial_balance(db_session)
        total_row = [r for r in tb if r["account_code"] == "TOTAL"][0]
        assert D(total_row["total_debit"]) == D(total_row["total_credit"])

    def test_refund(self, db_session):
        contract = _make_contract(db_session)
        ms = contract.milestones[0]
        inv = _achieve_and_invoice(db_session, contract.id, ms.id)

        receive_payment(
            db_session,
            PaymentCreate(
                external_transaction_id="TXN-REF",
                contract_id=contract.id,
                payment_date=date(2026, 4, 10),
                currency="USD",
                amount=inv.total_amount,
                payer="Acme",
                invoice_ids=[inv.id],
            ),
        )
        db_session.flush()

        refund = create_refund(
            db_session,
            RefundCreate(
                invoice_id=inv.id,
                refund_date=date(2026, 5, 1),
                amount=D("5000"),
                currency="USD",
                reason="Partial service credit",
            ),
        )
        db_session.flush()
        db_session.refresh(inv)
        assert inv.refunded_amount == D("5000.000000")

    def test_refund_exceeds_paid_raises(self, db_session):
        contract = _make_contract(db_session)
        ms = contract.milestones[0]
        inv = _achieve_and_invoice(db_session, contract.id, ms.id)

        with pytest.raises(InvalidPaymentStateError):
            create_refund(
                db_session,
                RefundCreate(
                    invoice_id=inv.id,
                    refund_date=date(2026, 5, 1),
                    amount=D("5000"),
                    currency="USD",
                    reason="No payment yet",
                ),
            )

    def test_write_off(self, db_session):
        contract = _make_contract(db_session)
        ms = contract.milestones[0]
        inv = _achieve_and_invoice(db_session, contract.id, ms.id)

        wo = create_write_off(
            db_session,
            WriteOffCreate(
                invoice_id=inv.id,
                writeoff_date=date(2026, 6, 1),
                amount=inv.total_amount,
                currency="USD",
                reason="Customer bankruptcy",
            ),
        )
        db_session.flush()
        db_session.refresh(inv)
        assert inv.status == InvoiceStatus.SETTLED
        assert inv.written_off_amount == inv.total_amount

    def test_write_off_with_netting(self, db_session):
        contract = _make_contract(db_session)
        ms1 = contract.milestones[0]
        ms2 = contract.milestones[1]

        achieve_milestone(db_session, ms1.id, date(2026, 3, 15))
        achieve_milestone(db_session, ms2.id, date(2026, 6, 15))

        inv1 = create_invoice_from_milestones(
            db_session,
            InvoiceCreateFromMilestone(
                milestone_ids=[ms1.id],
                invoice_date=date(2026, 3, 20),
                due_date=date(2026, 4, 20),
                currency="USD",
            ),
        )
        issue_invoice(db_session, inv1.id)

        inv2 = create_invoice_from_milestones(
            db_session,
            InvoiceCreateFromMilestone(
                milestone_ids=[ms2.id],
                invoice_date=date(2026, 6, 20),
                due_date=date(2026, 7, 20),
                currency="USD",
            ),
        )
        issue_invoice(db_session, inv2.id)
        db_session.flush()

        receive_payment(
            db_session,
            PaymentCreate(
                external_transaction_id="TXN-NET",
                contract_id=contract.id,
                payment_date=date(2026, 4, 10),
                currency="USD",
                amount=inv1.total_amount,
                payer="Acme",
                invoice_ids=[inv1.id],
            ),
        )
        db_session.flush()

        net_amount = D("5000")
        wo = create_write_off(
            db_session,
            WriteOffCreate(
                invoice_id=inv2.id,
                writeoff_date=date(2026, 7, 1),
                amount=net_amount,
                currency="USD",
                reason="Netting against credit note",
                netting_invoice_id=inv1.id,
            ),
        )
        db_session.flush()
        db_session.refresh(inv2)
        assert inv2.written_off_amount == net_amount


class TestInvoiceStateMachine:
    def test_cannot_void_issued_invoice(self, db_session):
        contract = _make_contract(db_session)
        ms = contract.milestones[0]
        inv = _achieve_and_invoice(db_session, contract.id, ms.id)

        with pytest.raises(InvalidInvoiceStatusError, match="Only DRAFT"):
            void_invoice(db_session, inv.id)

    def test_cannot_issue_already_issued(self, db_session):
        contract = _make_contract(db_session)
        ms = contract.milestones[0]
        inv = _achieve_and_invoice(db_session, contract.id, ms.id)

        with pytest.raises(InvalidInvoiceStatusError):
            issue_invoice(db_session, inv.id)

    def test_void_draft_invoice(self, db_session):
        contract = _make_contract(db_session)
        ms = contract.milestones[0]
        inv = create_invoice_from_milestones(
            db_session,
            InvoiceCreateFromMilestone(
                milestone_ids=[ms.id],
                invoice_date=date(2026, 3, 20),
                due_date=date(2026, 4, 20),
                currency="USD",
            ),
        )
        db_session.flush()
        result = void_invoice(db_session, inv.id)
        db_session.flush()
        assert result.status == InvoiceStatus.VOIDED
