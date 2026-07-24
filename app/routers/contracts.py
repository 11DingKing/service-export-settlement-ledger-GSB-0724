"""Contract and milestone endpoints."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Contract, ContractStatus, Milestone, MilestoneStatus
from app.schemas import (
    ContractCreate,
    ContractOut,
    MilestoneCreate,
    MilestoneOut,
    MilestoneStatusUpdate,
)

router = APIRouter(prefix="/contracts", tags=["contracts"])


@router.post("", response_model=ContractOut, status_code=201)
def create_contract(payload: ContractCreate, db: Session = Depends(get_db)) -> Contract:
    if db.execute(select(Contract).where(Contract.code == payload.code)).scalar_one_or_none():
        raise HTTPException(409, f"contract code {payload.code} already exists")
    contract = Contract(
        code=payload.code,
        customer=payload.customer,
        currency=payload.currency.upper(),
        status=ContractStatus.ACTIVE,
        discount_tiers=[t.model_dump(mode="json") for t in payload.discount_tiers],
        signed_date=payload.signed_date,
    )
    db.add(contract)
    db.flush()
    return contract


@router.get("", response_model=list[ContractOut])
def list_contracts(db: Session = Depends(get_db)) -> list[Contract]:
    return list(db.execute(select(Contract)).scalars())


@router.get("/{contract_id}", response_model=ContractOut)
def get_contract(contract_id: int, db: Session = Depends(get_db)) -> Contract:
    contract = db.get(Contract, contract_id)
    if contract is None:
        raise HTTPException(404, "contract not found")
    return contract


@router.post("/{contract_id}/milestones", response_model=MilestoneOut, status_code=201)
def add_milestone(
    contract_id: int, payload: MilestoneCreate, db: Session = Depends(get_db)
) -> Milestone:
    contract = db.get(Contract, contract_id)
    if contract is None:
        raise HTTPException(404, "contract not found")
    milestone = Milestone(
        contract_id=contract_id,
        name=payload.name,
        sequence=payload.sequence,
        amount=payload.amount,
        sla_penalty_rate=payload.sla_penalty_rate,
        due_date=payload.due_date,
    )
    db.add(milestone)
    db.flush()
    return milestone


@router.get("/{contract_id}/milestones", response_model=list[MilestoneOut])
def list_milestones(contract_id: int, db: Session = Depends(get_db)) -> list[Milestone]:
    return list(
        db.execute(
            select(Milestone).where(Milestone.contract_id == contract_id).order_by(Milestone.sequence)
        ).scalars()
    )


@router.patch("/milestones/{milestone_id}", response_model=MilestoneOut)
def update_milestone_status(
    milestone_id: int, payload: MilestoneStatusUpdate, db: Session = Depends(get_db)
) -> Milestone:
    milestone = db.get(Milestone, milestone_id)
    if milestone is None:
        raise HTTPException(404, "milestone not found")
    try:
        milestone.status = MilestoneStatus(payload.status)
    except ValueError:
        raise HTTPException(422, f"invalid milestone status {payload.status}")
    db.flush()
    return milestone
