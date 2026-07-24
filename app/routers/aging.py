from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, Query

from app.services.aging_service import get_ar_aging
from app.database import get_db
from sqlalchemy.orm import Session

router = APIRouter(prefix="/api/ar-aging", tags=["ar-aging"])


@router.get("", response_model=dict[str, Any])
def ar_aging_endpoint(
    as_of: date | None = Query(None),
    db: Session = Depends(get_db),
):
    return get_ar_aging(db, as_of)
