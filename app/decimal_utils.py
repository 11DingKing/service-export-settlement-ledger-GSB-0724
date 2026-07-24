from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP, getcontext
from typing import Iterable

from app.constants import currency_decimals

getcontext().prec = 50

D0 = Decimal("0")
D1 = Decimal("1")
CENT = Decimal("0.01")


def to_decimal(value) -> Decimal:
    if value is None:
        return D0
    if isinstance(value, Decimal):
        return value
    if isinstance(value, float):
        raise TypeError(
            "Floating point values are forbidden in monetary arithmetic. "
            f"Got float: {value!r}. Pass str, int or Decimal instead."
        )
    return Decimal(str(value))


def quantize_money(amount: Decimal, currency: str) -> Decimal:
    places = currency_decimals(currency)
    q = Decimal(10) ** -places
    return amount.quantize(q, rounding=ROUND_HALF_UP)


def quantize_rate(rate: Decimal) -> Decimal:
    return rate.quantize(Decimal("0.00000001"), rounding=ROUND_HALF_UP)


def round_lines_then_sum(lines: Iterable[Decimal], currency: str) -> tuple[Decimal, Decimal]:
    """Round every line to currency precision, then sum.

    Returns (rounded_sum, rounding_difference) where rounding_difference is
    rounded_sum - rounded(sum_of_unrounded).
    """
    unrounded = D0
    rounded_sum = D0
    for ln in lines:
        ln = to_decimal(ln)
        unrounded += ln
        rounded_sum += quantize_money(ln, currency)
    rounding_diff = rounded_sum - quantize_money(unrounded, currency)
    return quantize_money(rounded_sum, currency), quantize_money(rounding_diff, currency)


def convert_currency(amount: Decimal, rate: Decimal) -> Decimal:
    """Convert amount using given rate. Does NOT round here - caller decides precision."""
    return to_decimal(amount) * to_decimal(rate)


def safe_add(*amounts: Decimal) -> Decimal:
    total = D0
    for a in amounts:
        total += to_decimal(a)
    return total


def safe_sub(a: Decimal, b: Decimal) -> Decimal:
    return to_decimal(a) - to_decimal(b)


def safe_mul(a: Decimal, b: Decimal) -> Decimal:
    return to_decimal(a) * to_decimal(b)


def is_zero(amount: Decimal) -> bool:
    return to_decimal(amount) == D0
