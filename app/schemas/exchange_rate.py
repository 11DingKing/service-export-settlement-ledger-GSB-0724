from datetime import date
from decimal import Decimal
from typing import Optional

from pydantic import BaseModel, ConfigDict


class ExchangeRateCreate(BaseModel):
    from_currency: str
    to_currency: str
    rate: Decimal
    effective_date: date


class ExchangeRateResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    from_currency: str
    to_currency: str
    rate: Decimal
    effective_date: date
    version: int
