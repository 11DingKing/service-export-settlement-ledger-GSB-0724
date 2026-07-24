import pytest
from datetime import date
from decimal import Decimal

from app.schemas.contract import ContractCreate, LineItemCreate, MilestoneCreate
from app.schemas.invoice import InvoiceCreateCustom, InvoiceLineCreate
from app.services.contract_service import activate_contract, create_contract
from app.services.decimal_utils import D, round_money, sum_rounded, ZERO
from app.services.invoice_service import create_invoice_custom, issue_invoice
from app.models.contract import LineItemType


class TestRounding:
    def test_line_by_line_rounding_then_sum(self, db_session):
        amounts = [D("0.001"), D("0.001"), D("0.001")]
        rounded_total, diff = sum_rounded(amounts)
        assert rounded_total == D("0.003")
        assert diff == ZERO

    def test_rounding_difference_recorded(self, db_session):
        contract = create_contract(
            db_session,
            ContractCreate(
                contract_number="CTR-RND-001",
                customer_name="Rounding Test",
                contract_date=date(2026, 1, 15),
                currency="USD",
                line_items=[],
                milestones=[],
            ),
        )
        activate_contract(db_session, contract.id)
        db_session.flush()

        inv = create_invoice_custom(
            db_session,
            InvoiceCreateCustom(
                contract_id=contract.id,
                invoice_date=date(2026, 3, 20),
                due_date=date(2026, 4, 20),
                currency="USD",
                lines=[
                    InvoiceLineCreate(
                        description="Sub-item A",
                        line_type="custom",
                        quantity=D("1"),
                        unit_price=D("0.003"),
                    ),
                    InvoiceLineCreate(
                        description="Sub-item B",
                        line_type="custom",
                        quantity=D("1"),
                        unit_price=D("0.003"),
                    ),
                    InvoiceLineCreate(
                        description="Sub-item C",
                        line_type="custom",
                        quantity=D("1"),
                        unit_price=D("0.004"),
                    ),
                ],
            ),
        )
        db_session.flush()
        issue_invoice(db_session, inv.id)
        db_session.flush()

        db_session.refresh(inv)
        line_sum = sum((round_money(l.line_amount) for l in inv.lines), ZERO)
        assert inv.subtotal == round_money(line_sum)

    def test_fx_conversion_rounding(self, db_session):
        contract = create_contract(
            db_session,
            ContractCreate(
                contract_number="CTR-FX-RND",
                customer_name="FX Rounding Test",
                contract_date=date(2026, 1, 15),
                currency="USD",
                line_items=[],
                milestones=[],
            ),
        )
        activate_contract(db_session, contract.id)
        db_session.flush()

        inv = create_invoice_custom(
            db_session,
            InvoiceCreateCustom(
                contract_id=contract.id,
                invoice_date=date(2026, 3, 20),
                due_date=date(2026, 4, 20),
                currency="CNY",
                lines=[
                    InvoiceLineCreate(
                        description="Item 1",
                        line_type="custom",
                        quantity=D("1"),
                        unit_price=D("100"),
                    ),
                ],
            ),
        )
        db_session.flush()

        db_session.refresh(inv)
        assert inv.exchange_rate == D("7.240000")
        assert inv.exchange_rate_version == 1
        assert inv.currency == "CNY"
        assert inv.contract_currency == "USD"
