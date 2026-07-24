from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import FxRate, FxVersion
from app.decimal_utils import to_decimal, quantize_rate, D0, D1


class FxError(Exception):
    pass


def get_latest_version_for_date(db: Session, business_date: date) -> Optional[FxVersion]:
    stmt = (
        select(FxVersion)
        .where(FxVersion.effective_date <= business_date)
        .order_by(FxVersion.effective_date.desc(), FxVersion.version.desc())
        .limit(1)
    )
    return db.scalar(stmt)


def _rate_in_version(version: FxVersion, from_ccy: str, to_ccy: str) -> Optional[Decimal]:
    from_ccy = from_ccy.upper()
    to_ccy = to_ccy.upper()
    if from_ccy == to_ccy:
        return D1
    for r in version.rates:
        if r.from_ccy.upper() == from_ccy and r.to_ccy.upper() == to_ccy:
            return to_decimal(r.rate)
    # inverse
    for r in version.rates:
        if r.from_ccy.upper() == to_ccy and r.to_ccy.upper() == from_ccy:
            inv = to_decimal(r.rate)
            if inv == D0:
                return None
            return quantize_rate(D1 / inv)
    # triangulate via USD
    usd = "USD"
    if from_ccy != usd and to_ccy != usd:
        a = _rate_in_version(version, from_ccy, usd)
        b = _rate_in_version(version, usd, to_ccy)
        if a is not None and b is not None:
            return quantize_rate(a * b)
    return None


def resolve_rate(db: Session, from_ccy: str, to_ccy: str, business_date: date) -> tuple[Decimal, int]:
    """Returns (rate, fx_version_id). rate = how many units of to_ccy per 1 unit of from_ccy."""
    from_ccy = from_ccy.upper()
    to_ccy = to_ccy.upper()
    if from_ccy == to_ccy:
        v = get_latest_version_for_date(db, business_date)
        return D1, (v.id if v else None)  # type: ignore[return-value]
    version = get_latest_version_for_date(db, business_date)
    if version is None:
        raise FxError(f"No FX version defined on or before {business_date}")
    rate = _rate_in_version(version, from_ccy, to_ccy)
    if rate is None:
        raise FxError(f"No FX rate from {from_ccy} to {to_ccy} in version {version.version} ({version.effective_date})")
    return quantize_rate(rate), version.id


def convert(db: Session, amount: Decimal, from_ccy: str, to_ccy: str, business_date: date) -> tuple[Decimal, Decimal, int]:
    """Returns (converted_amount_unrounded, rate, fx_version_id)."""
    rate, vid = resolve_rate(db, from_ccy, to_ccy, business_date)
    converted = to_decimal(amount) * rate
    return converted, rate, vid


def get_version(db: Session, version_id: int) -> FxVersion:
    v = db.get(FxVersion, version_id)
    if v is None:
        raise FxError(f"FX version {version_id} not found")
    return v


def rate_for_version(db: Session, version_id: Optional[int], from_ccy: str, to_ccy: str) -> Decimal:
    from_ccy = from_ccy.upper()
    to_ccy = to_ccy.upper()
    if from_ccy == to_ccy:
        return D1
    if version_id is None:
        return D1
    v = get_version(db, version_id)
    r = _rate_in_version(v, from_ccy, to_ccy)
    if r is None:
        raise FxError(f"No FX rate from {from_ccy} to {to_ccy} in version {v.version}")
    return r
