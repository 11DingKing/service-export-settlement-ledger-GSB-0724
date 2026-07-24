from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Optional

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.decimal_utils import to_decimal, quantize_money, D0
from app.models import Contract, Milestone
from app.constants import ContractStatus, MilestoneStatus
from app.services.numbering import next_contract_no
from app import schemas


def create_contract(db: Session, data: schemas.ContractCreate) -> Contract:
    ccy = data.contract_ccy.upper()
    contract = Contract(
        contract_no=data.contract_no or next_contract_no(db),
        customer_name=data.customer_name,
        contract_ccy=ccy,
        signed_date=data.signed_date,
        status=ContractStatus.DRAFT.value,
        total_amount=quantize_money(to_decimal(data.total_amount), ccy),
        description=data.description or "",
    )
    db.add(contract)
    db.flush()
    for m in data.milestones:
        db.add(Milestone(
            contract_id=contract.id,
            name=m.name,
            description=m.description or "",
            due_date=m.due_date,
            weight_pct=to_decimal(m.weight_pct),
            fixed_amount=quantize_money(to_decimal(m.fixed_amount), ccy),
            status=MilestoneStatus.PLANNED.value,
        ))
    db.flush()
    return contract


def get_contract(db: Session, contract_id: int) -> Contract:
    c = db.get(Contract, contract_id)
    if c is None:
        raise HTTPException(404, "Contract not found")
    return c


def list_contracts(db: Session) -> list[Contract]:
    return list(db.scalars(select(Contract).order_by(Contract.id)).all())


def update_contract_status(db: Session, contract_id: int, status: str) -> Contract:
    c = get_contract(db, contract_id)
    valid = {s.value for s in ContractStatus}
    if status not in valid:
        raise HTTPException(400, f"Invalid contract status: {status}")
    c.status = status
    db.flush()
    return c


def complete_milestone(db: Session, milestone_id: int, completed_date: date) -> Milestone:
    m = db.get(Milestone, milestone_id)
    if m is None:
        raise HTTPException(404, "Milestone not found")
    m.completed_date = completed_date
    m.status = MilestoneStatus.COMPLETED.value
    db.flush()
    return m


def add_milestone(db: Session, contract_id: int, data: schemas.MilestoneCreate) -> Milestone:
    c = get_contract(db, contract_id)
    m = Milestone(
        contract_id=c.id,
        name=data.name,
        description=data.description or "",
        due_date=data.due_date,
        weight_pct=to_decimal(data.weight_pct),
        fixed_amount=quantize_money(to_decimal(data.fixed_amount), c.contract_ccy),
        status=MilestoneStatus.PLANNED.value,
    )
    db.add(m)
    db.flush()
    return m
