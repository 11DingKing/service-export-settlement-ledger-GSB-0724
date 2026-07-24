from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.database import get_db
from app.services.accounting import get_trial_balance

router = APIRouter(prefix="/api/trial-balance", tags=["trial-balance"])


@router.get("", response_model=list[dict[str, Any]])
def trial_balance_endpoint(db: Session = Depends(get_db)):
    return get_trial_balance(db)
