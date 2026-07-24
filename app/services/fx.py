"""Foreign-exchange conversion.

Rates are maintained in the ``exchange_rates`` table. For a given business date and
(source, target) pair we pick the row with the greatest ``effective_date`` that is
not after the business date; among ties on date we pick the greatest ``version``.
The chosen ``version`` and ``rate`` are returned so callers can persist exactly
which rate was used. Reverse pairs (target->source) are supported by inversion.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import ExchangeRate
from app.services.money import round_rate, to_decimal


class RateNotFoundError(LookupError):
    """No maintained rate exists for the requested pair and business date."""


@dataclass(frozen=True)
class ResolvedRate:
    rate: Decimal   # multiply source amount by this to get target amount
    version: int
    inverted: bool


def resolve_rate(
    db: Session, source: str, target: str, business_date: dt.date
) -> ResolvedRate:
    """Return the rate converting *source* currency into *target* currency."""
    source = source.upper()
    target = target.upper()
    if source == target:
        return ResolvedRate(rate=Decimal(1), version=0, inverted=False)

    direct = _lookup(db, source, target, business_date)
    if direct is not None:
        return ResolvedRate(rate=to_decimal(direct.rate), version=direct.version, inverted=False)

    reverse = _lookup(db, target, source, business_date)
    if reverse is not None:
        inv = round_rate(Decimal(1) / to_decimal(reverse.rate))
        return ResolvedRate(rate=inv, version=reverse.version, inverted=True)

    raise RateNotFoundError(
        f"no exchange rate for {source}->{target} on or before {business_date.isoformat()}"
    )


def _lookup(db: Session, base: str, quote: str, business_date: dt.date) -> ExchangeRate | None:
    stmt = (
        select(ExchangeRate)
        .where(
            ExchangeRate.base_currency == base,
            ExchangeRate.quote_currency == quote,
            ExchangeRate.effective_date <= business_date,
        )
        .order_by(ExchangeRate.effective_date.desc(), ExchangeRate.version.desc())
        .limit(1)
    )
    return db.execute(stmt).scalar_one_or_none()
