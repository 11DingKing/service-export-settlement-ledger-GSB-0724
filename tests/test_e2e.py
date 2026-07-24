import pytest
from datetime import date
from decimal import Decimal

from app.models.accounting import AccountingEntry
from app.models.invoice import InvoiceStatus
from app.schemas.contract import (
    ContractCreate,
    LineItemCreate,
    MilestoneCreate,
    MilestoneAchieve,
    UsageRecordCreate,
    DiscountTierCreate,
    SLAPenaltyRuleCreate,
)
from app.schemas.invoice import (
    InvoiceCreateFromMilestone,
    InvoiceCreateFromUsage,
)
from app.schemas.payment import PaymentCreate
from app.schemas.refund_writeoff import RefundCreate, WriteOffCreate
from app.services.accounting import get_trial_balance
from app.services.aging_service import get_ar_aging
from app.services.contract_service import (
    activate_contract,
    achieve_milestone,
    create_contract,
    record_usage,
)
from app.services.decimal_utils import D
from app.services.invoice_service import (
    create_invoice_from_milestones,
    create_invoice_from_usage,
    issue_invoice,
)
from app.services.payment_service import create_refund, create_write_off, receive_payment
from app.models.contract import LineItemType


class TestEndToEnd:
    def test_full_contract_lifecycle(self, db_session):
        contract = create_contract(
            db_session,
            ContractCreate(
                contract_number="CTR-E2E-001",
                customer_name="Global Services Inc",
                contract_date=date(2026, 1, 15),
                currency="USD",
                line_items=[
                    LineItemCreate(
                        line_type=LineItemType.EQUIPMENT,
                        description="Network Equipment Package",
                        unit_price=D("120000"),
                        quantity=D("1"),
                    ),
                    LineItemCreate(
                        line_type=LineItemType.SOFTWARE_LICENSE,
                        description="Annual Platform License",
                        unit_price=D("25000"),
                        quantity=D("2"),
                    ),
                    LineItemCreate(
                        line_type=LineItemType.TRAINING,
                        description="Team Training (5 days)",
                        unit_price=D("3000"),
                        quantity=D("5"),
                    ),
                    LineItemCreate(
                        line_type=LineItemType.OPERATIONS,
                        description="12-month Ops Support",
                        unit_price=D("8000"),
                        quantity=D("12"),
                    ),
                    LineItemCreate(
                        line_type=LineItemType.LOCALIZATION,
                        description="Localization Package",
                        unit_price=D("15000"),
                        quantity=D("1"),
                    ),
                ],
                milestones=[
                    MilestoneCreate(
                        name="Contract Signed & Equipment Ordered",
                        due_date=date(2026, 2, 1),
                        amount=D("120000"),
                        billing_percentage=D("40"),
                    ),
                    MilestoneCreate(
                        name="Equipment Delivered & Installed",
                        due_date=date(2026, 4, 1),
                        amount=D("80000"),
                        billing_percentage=D("30"),
                    ),
                    MilestoneCreate(
                        name="Training Complete & Go-Live",
                        due_date=date(2026, 6, 1),
                        amount=D("60000"),
                        billing_percentage=D("20"),
                    ),
                    MilestoneCreate(
                        name="Ops Handover & Final Acceptance",
                        due_date=date(2026, 12, 1),
                        amount=D("40000"),
                        billing_percentage=D("10"),
                    ),
                ],
                discount_tiers=[
                    DiscountTierCreate(lower_bound=D("0"), upper_bound=D("100000"), discount_percentage=D("0")),
                    DiscountTierCreate(lower_bound=D("100000"), upper_bound=D("200000"), discount_percentage=D("3")),
                    DiscountTierCreate(lower_bound=D("200000"), upper_bound=None, discount_percentage=D("5")),
                ],
                sla_penalty_rules=[
                    SLAPenaltyRuleCreate(
                        metric_name="uptime_percent",
                        threshold=D("99.5"),
                        penalty_type="percentage",
                        penalty_value=D("2"),
                    )
                ],
            ),
        )
        activate_contract(db_session, contract.id)
        db_session.flush()
        assert contract.status.value == "active"
        assert contract.total_amount == D("296000")

        achieve_milestone(db_session, contract.milestones[0].id, date(2026, 1, 30))
        inv1 = create_invoice_from_milestones(
            db_session,
            InvoiceCreateFromMilestone(
                milestone_ids=[contract.milestones[0].id],
                invoice_date=date(2026, 2, 5),
                due_date=date(2026, 3, 5),
                currency="USD",
            ),
        )
        issue_invoice(db_session, inv1.id)
        db_session.flush()
        db_session.refresh(inv1)
        assert inv1.status == InvoiceStatus.ISSUED
        assert inv1.total_amount > D("0")

        pmt1 = receive_payment(
            db_session,
            PaymentCreate(
                external_transaction_id="TXN-E2E-001",
                contract_id=contract.id,
                payment_date=date(2026, 2, 20),
                currency="USD",
                amount=inv1.total_amount,
                payer="Global Services Inc",
                invoice_ids=[inv1.id],
            ),
        )
        db_session.flush()
        db_session.refresh(inv1)
        assert inv1.status == InvoiceStatus.SETTLED

        achieve_milestone(db_session, contract.milestones[1].id, date(2026, 3, 28))
        inv2 = create_invoice_from_milestones(
            db_session,
            InvoiceCreateFromMilestone(
                milestone_ids=[contract.milestones[1].id],
                invoice_date=date(2026, 4, 5),
                due_date=date(2026, 5, 5),
                currency="EUR",
            ),
        )
        issue_invoice(db_session, inv2.id)
        db_session.flush()
        db_session.refresh(inv2)
        assert inv2.currency == "EUR"
        assert inv2.exchange_rate is not None
        assert inv2.exchange_rate_version == 1

        usage = record_usage(
            db_session,
            contract.id,
            UsageRecordCreate(
                description="Additional API calls (overage)",
                quantity=D("50000"),
                unit_price=D("0.01"),
                usage_date=date(2026, 4, 15),
            ),
        )
        db_session.flush()
        assert usage.amount == D("500.000000")

        achieve_milestone(db_session, contract.milestones[2].id, date(2026, 5, 28))
        inv3 = create_invoice_from_milestones(
            db_session,
            InvoiceCreateFromMilestone(
                milestone_ids=[contract.milestones[2].id],
                invoice_date=date(2026, 6, 5),
                due_date=date(2026, 7, 5),
                currency="USD",
            ),
        )
        issue_invoice(db_session, inv3.id)
        db_session.flush()

        pmt2 = receive_payment(
            db_session,
            PaymentCreate(
                external_transaction_id="TXN-E2E-002",
                contract_id=contract.id,
                payment_date=date(2026, 5, 1),
                currency="USD",
                amount=D("100000"),
                payer="Global Services Inc",
                invoice_ids=[inv2.id],
            ),
        )
        db_session.flush()

        refund = create_refund(
            db_session,
            RefundCreate(
                invoice_id=inv1.id,
                refund_date=date(2026, 6, 15),
                amount=D("5000"),
                currency="USD",
                reason="SLA credit for downtime",
            ),
        )
        db_session.flush()
        db_session.refresh(inv1)
        assert inv1.refunded_amount == D("5000.000000")

        achieve_milestone(db_session, contract.milestones[3].id, date(2026, 11, 28))
        inv4 = create_invoice_from_milestones(
            db_session,
            InvoiceCreateFromMilestone(
                milestone_ids=[contract.milestones[3].id],
                invoice_date=date(2026, 12, 5),
                due_date=date(2027, 1, 5),
                currency="USD",
                sla_metrics={"uptime_percent": D("99.0")},
            ),
        )
        issue_invoice(db_session, inv4.id)
        db_session.flush()
        db_session.refresh(inv4)
        assert inv4.penalty_amount > D("0")

        wo = create_write_off(
            db_session,
            WriteOffCreate(
                invoice_id=inv4.id,
                writeoff_date=date(2027, 3, 1),
                amount=D("1000"),
                currency="USD",
                reason="Disputed amount - negotiated settlement",
            ),
        )
        db_session.flush()

        tb = get_trial_balance(db_session)
        total_row = [r for r in tb if r["account_code"] == "TOTAL"][0]
        assert D(total_row["total_debit"]) == D(total_row["total_credit"]), (
            f"Trial balance not balanced: debits={total_row['total_debit']}, credits={total_row['total_credit']}"
        )

        aging = get_ar_aging(db_session, as_of_date=date(2026, 12, 31))
        assert "buckets" in aging
        assert "total_outstanding" in aging
        assert aging["invoice_count"] >= 0

        entry_count = db_session.query(AccountingEntry).count()
        assert entry_count > 0
        db_session.commit()
