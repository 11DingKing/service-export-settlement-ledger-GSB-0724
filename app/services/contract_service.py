from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.contract import (
    Contract,
    ContractLineItem,
    ContractStatus,
    DiscountTier,
    Milestone,
    MilestoneStatus,
    SLAPenaltyRule,
    UsageRecord,
)
from app.schemas.contract import ContractCreate, MilestoneCreate, UsageRecordCreate
from app.services.decimal_utils import D, round_money, safe_add, safe_mul, sum_rounded, ZERO


def create_contract(db: Session, data: ContractCreate) -> Contract:
    line_items = []
    total = ZERO
    for li in data.line_items:
        amt = round_money(D(li.unit_price) * D(li.quantity))
        total += amt
        line_items.append(
            ContractLineItem(
                line_type=li.line_type,
                description=li.description,
                unit_price=round_money(li.unit_price),
                quantity=round_money(li.quantity),
                amount=amt,
                sort_order=li.sort_order,
            )
        )

    contract = Contract(
        contract_number=data.contract_number,
        customer_name=data.customer_name,
        contract_date=data.contract_date,
        currency=data.currency.upper(),
        status=ContractStatus.DRAFT,
        total_amount=round_money(total),
        notes=data.notes,
        line_items=line_items,
    )

    for m in data.milestones:
        contract.milestones.append(
            Milestone(
                name=m.name,
                description=m.description,
                due_date=m.due_date,
                amount=round_money(m.amount),
                billing_percentage=round_money(m.billing_percentage),
                status=MilestoneStatus.PENDING,
            )
        )

    for dt in data.discount_tiers:
        contract.discount_tiers.append(
            DiscountTier(
                lower_bound=round_money(dt.lower_bound),
                upper_bound=round_money(dt.upper_bound) if dt.upper_bound is not None else None,
                discount_percentage=round_money(dt.discount_percentage),
                sort_order=dt.sort_order,
            )
        )

    for sr in data.sla_penalty_rules:
        contract.sla_penalty_rules.append(
            SLAPenaltyRule(
                metric_name=sr.metric_name,
                threshold=round_money(sr.threshold),
                penalty_type=sr.penalty_type,
                penalty_value=round_money(sr.penalty_value),
                breach_direction=sr.breach_direction,
                description=sr.description,
            )
        )

    db.add(contract)
    db.flush()
    return contract


def activate_contract(db: Session, contract_id: int) -> Contract:
    contract = db.get(Contract, contract_id)
    if not contract:
        raise ValueError(f"Contract {contract_id} not found")
    if contract.status != ContractStatus.DRAFT:
        raise ValueError(f"Contract {contract_id} is not in DRAFT status, cannot activate")
    contract.status = ContractStatus.ACTIVE
    db.flush()
    return contract


def achieve_milestone(db: Session, milestone_id: int, achieved_date: date) -> Milestone:
    milestone = db.get(Milestone, milestone_id)
    if not milestone:
        raise ValueError(f"Milestone {milestone_id} not found")
    if milestone.status == MilestoneStatus.CANCELLED:
        raise ValueError(f"Milestone {milestone_id} is cancelled")
    milestone.status = MilestoneStatus.ACHIEVED
    milestone.achieved_date = achieved_date
    db.flush()
    return milestone


def record_usage(db: Session, contract_id: int, data: UsageRecordCreate) -> UsageRecord:
    contract = db.get(Contract, contract_id)
    if not contract:
        raise ValueError(f"Contract {contract_id} not found")
    amount = round_money(D(data.quantity) * D(data.unit_price))
    record = UsageRecord(
        contract_id=contract_id,
        description=data.description,
        quantity=round_money(data.quantity),
        unit_price=round_money(data.unit_price),
        amount=amount,
        usage_date=data.usage_date,
        billed=False,
    )
    db.add(record)
    db.flush()
    return record


def get_contract(db: Session, contract_id: int) -> Contract | None:
    return db.get(Contract, contract_id)


def list_contracts(db: Session) -> list[Contract]:
    return list(db.execute(select(Contract)).scalars().all())
