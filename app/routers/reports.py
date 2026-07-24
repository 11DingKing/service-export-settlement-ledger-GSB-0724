"""Reporting endpoints: trial balance and AR aging."""
from __future__ import annotations

import datetime as dt

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.database import get_db
from app.services import aging as aging_service
from app.services import ledger

router = APIRouter(tags=["reports"])


@router.get("/trial-balance")
def trial_balance(db: Session = Depends(get_db)) -> dict:
    rows = ledger.trial_balance(db)
    return {"balanced": ledger.is_balanced(db), "accounts": rows}


@router.get("/aging")
def aging(as_of: dt.date | None = None, db: Session = Depends(get_db)) -> dict:
    return aging_service.aging_report(db, as_of=as_of)
