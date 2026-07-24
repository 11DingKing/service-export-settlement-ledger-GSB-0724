from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.database import get_db
from app.schemas.contract import (
    ContractCreate,
    ContractResponse,
    UsageRecordCreate,
    UsageRecordResponse,
)
from app.services.contract_service import (
    activate_contract,
    create_contract,
    get_contract,
    list_contracts,
    record_usage,
)

router = APIRouter(prefix="/api/contracts", tags=["contracts"])


@router.post("", response_model=ContractResponse, status_code=201)
def create_contract_endpoint(data: ContractCreate, db: Session = Depends(get_db)):
    try:
        contract = create_contract(db, data)
        db.commit()
        return contract
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))


@router.get("", response_model=list[ContractResponse])
def list_contracts_endpoint(db: Session = Depends(get_db)):
    return list_contracts(db)


@router.get("/{contract_id}", response_model=ContractResponse)
def get_contract_endpoint(contract_id: int, db: Session = Depends(get_db)):
    contract = get_contract(db, contract_id)
    if not contract:
        raise HTTPException(status_code=404, detail="Contract not found")
    return contract


@router.post("/{contract_id}/activate", response_model=ContractResponse)
def activate_contract_endpoint(contract_id: int, db: Session = Depends(get_db)):
    try:
        contract = activate_contract(db, contract_id)
        db.commit()
        return contract
    except ValueError as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))


@router.post(
    "/{contract_id}/usage", response_model=UsageRecordResponse, status_code=201
)
def record_usage_endpoint(
    contract_id: int, data: UsageRecordCreate, db: Session = Depends(get_db)
):
    try:
        record = record_usage(db, contract_id, data)
        db.commit()
        return record
    except ValueError as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))
