from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.exchange_rate import ExchangeRate
from app.schemas.exchange_rate import ExchangeRateCreate, ExchangeRateResponse
from app.services.currency import create_rate, get_rate

router = APIRouter(prefix="/api/exchange-rates", tags=["exchange-rates"])


@router.post("", response_model=ExchangeRateResponse, status_code=201)
def create_exchange_rate_endpoint(
    data: ExchangeRateCreate, db: Session = Depends(get_db)
):
    try:
        rate = create_rate(
            db,
            data.from_currency.upper(),
            data.to_currency.upper(),
            data.rate,
            data.effective_date,
        )
        db.commit()
        return rate
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))


@router.get("", response_model=list[ExchangeRateResponse])
def list_exchange_rates_endpoint(db: Session = Depends(get_db)):
    return list(db.execute(select(ExchangeRate).order_by(ExchangeRate.effective_date.desc())).scalars().all())


@router.get("/lookup", response_model=dict[str, Any])
def lookup_rate_endpoint(
    from_currency: str,
    to_currency: str,
    business_date: date,
    db: Session = Depends(get_db),
):
    try:
        rate, version = get_rate(db, from_currency.upper(), to_currency.upper(), business_date)
        return {
            "from_currency": from_currency.upper(),
            "to_currency": to_currency.upper(),
            "business_date": str(business_date),
            "rate": str(rate),
            "version": version,
        }
    except Exception as e:
        raise HTTPException(status_code=404, detail=str(e))
