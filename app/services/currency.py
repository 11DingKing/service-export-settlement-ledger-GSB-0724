from datetime import date
from decimal import Decimal

from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.models.exchange_rate import ExchangeRate
from app.services.decimal_utils import D, round_money


class ExchangeRateNotFoundError(Exception):
    pass


def get_rate(
    db: Session,
    from_currency: str,
    to_currency: str,
    business_date: date,
) -> tuple[Decimal, int]:
    if from_currency == to_currency:
        return D("1"), 0

    stmt = (
        select(ExchangeRate)
        .where(
            ExchangeRate.from_currency == from_currency,
            ExchangeRate.to_currency == to_currency,
            ExchangeRate.effective_date <= business_date,
        )
        .order_by(desc(ExchangeRate.effective_date), desc(ExchangeRate.version))
        .limit(1)
    )
    rate = db.execute(stmt).scalar_one_or_none()
    if rate is None:
        reverse_stmt = (
            select(ExchangeRate)
            .where(
                ExchangeRate.from_currency == to_currency,
                ExchangeRate.to_currency == from_currency,
                ExchangeRate.effective_date <= business_date,
            )
            .order_by(desc(ExchangeRate.effective_date), desc(ExchangeRate.version))
            .limit(1)
        )
        reverse = db.execute(reverse_stmt).scalar_one_or_none()
        if reverse is None:
            raise ExchangeRateNotFoundError(
                f"No exchange rate found for {from_currency} -> {to_currency} "
                f"on or before {business_date}"
            )
        return round_money(D("1") / reverse.rate), reverse.version

    return rate.rate, rate.version


def convert_amount(
    db: Session,
    amount: Decimal,
    from_currency: str,
    to_currency: str,
    business_date: date,
) -> tuple[Decimal, Decimal, int]:
    rate, version = get_rate(db, from_currency, to_currency, business_date)
    converted = round_money(D(amount) * rate)
    return converted, rate, version


def create_rate(
    db: Session,
    from_currency: str,
    to_currency: str,
    rate: Decimal,
    effective_date: date,
) -> ExchangeRate:
    stmt = (
        select(ExchangeRate)
        .where(
            ExchangeRate.from_currency == from_currency,
            ExchangeRate.to_currency == to_currency,
            ExchangeRate.effective_date == effective_date,
        )
        .order_by(desc(ExchangeRate.version))
        .limit(1)
    )
    existing = db.execute(stmt).scalar_one_or_none()
    version = (existing.version + 1) if existing else 1

    new_rate = ExchangeRate(
        from_currency=from_currency,
        to_currency=to_currency,
        rate=D(rate),
        effective_date=effective_date,
        version=version,
    )
    db.add(new_rate)
    db.flush()
    return new_rate
