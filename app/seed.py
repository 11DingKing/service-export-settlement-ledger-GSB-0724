"""Seed data for local development and the acceptance script.

Creates a cross-border service contract (USD) for an overseas customer with:
* tiered discounts,
* several delivery milestones with SLA penalty rates,
* EUR/USD and CNY/USD exchange rates across two versions/dates,
* some metered usage records.

Idempotent: running twice will not duplicate the contract.
"""
from __future__ import annotations

import datetime as dt
from decimal import Decimal

from sqlalchemy import select

from app.database import SessionLocal
from app.models import (
    Contract,
    ContractStatus,
    ExchangeRate,
    Milestone,
    MilestoneStatus,
    UsageRecord,
)

CONTRACT_CODE = "EXP-2026-001"


def seed() -> None:
    db = SessionLocal()
    try:
        existing = db.execute(
            select(Contract).where(Contract.code == CONTRACT_CODE)
        ).scalar_one_or_none()
        if existing is not None:
            print(f"seed: contract {CONTRACT_CODE} already exists (id={existing.id}); skipping")
            return

        contract = Contract(
            code=CONTRACT_CODE,
            customer="Acme International GmbH",
            currency="USD",
            status=ContractStatus.ACTIVE,
            discount_tiers=[
                {"threshold": "50000", "rate": "0.05"},
                {"threshold": "100000", "rate": "0.10"},
            ],
            signed_date=dt.date(2026, 1, 15),
        )
        db.add(contract)
        db.flush()

        milestones = [
            Milestone(contract_id=contract.id, name="Device delivery", sequence=1,
                      amount=Decimal("120000"), sla_penalty_rate=Decimal("0.00"),
                      status=MilestoneStatus.DELIVERED, due_date=dt.date(2026, 3, 1)),
            Milestone(contract_id=contract.id, name="Software licensing", sequence=2,
                      amount=Decimal("60000"), sla_penalty_rate=Decimal("0.05"),
                      status=MilestoneStatus.DELIVERED, due_date=dt.date(2026, 4, 1)),
            Milestone(contract_id=contract.id, name="Training & localization", sequence=3,
                      amount=Decimal("30000"), sla_penalty_rate=Decimal("0.10"),
                      status=MilestoneStatus.PENDING, due_date=dt.date(2026, 6, 1)),
            Milestone(contract_id=contract.id, name="Operations (metered)", sequence=4,
                      amount=Decimal("0"), sla_penalty_rate=Decimal("0.00"),
                      status=MilestoneStatus.PENDING, due_date=dt.date(2026, 12, 1)),
        ]
        db.add_all(milestones)
        db.flush()

        rates = [
            # EUR -> USD, two versions on the same effective date and a later one.
            ExchangeRate(base_currency="EUR", quote_currency="USD", rate=Decimal("1.08000000"),
                         effective_date=dt.date(2026, 1, 1), version=1),
            ExchangeRate(base_currency="EUR", quote_currency="USD", rate=Decimal("1.10000000"),
                         effective_date=dt.date(2026, 3, 1), version=1),
            ExchangeRate(base_currency="EUR", quote_currency="USD", rate=Decimal("1.11500000"),
                         effective_date=dt.date(2026, 3, 1), version=2),
            # CNY -> USD.
            ExchangeRate(base_currency="CNY", quote_currency="USD", rate=Decimal("0.14000000"),
                         effective_date=dt.date(2026, 1, 1), version=1),
        ]
        db.add_all(rates)

        usage = [
            UsageRecord(contract_id=contract.id, milestone_id=milestones[3].id,
                        description="API calls (per 1k)", quantity=Decimal("1200"),
                        unit_price=Decimal("2.50"), usage_date=dt.date(2026, 5, 10)),
            UsageRecord(contract_id=contract.id, milestone_id=milestones[3].id,
                        description="Storage GB-month", quantity=Decimal("800"),
                        unit_price=Decimal("0.75"), usage_date=dt.date(2026, 5, 20)),
        ]
        db.add_all(usage)

        db.commit()
        print(f"seed: created contract {CONTRACT_CODE} (id={contract.id}) with "
              f"{len(milestones)} milestones, {len(rates)} rates, {len(usage)} usage records")
    finally:
        db.close()


if __name__ == "__main__":
    seed()
