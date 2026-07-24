"""Fixed-point decimal money utilities.

All monetary math in the system flows through this module. Floats are never used
for amounts: inputs are parsed with :func:`to_decimal` (rejecting float inputs)
and every result is quantized with :func:`round_money` using banker's-safe
``ROUND_HALF_UP`` at a per-currency scale.
"""
from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation, getcontext

# Wide precision so intermediate products (qty * price * rate) never lose digits
# before we deliberately quantize.
getcontext().prec = 50

# Currencies that carry zero decimal places (no minor unit).
_ZERO_DECIMAL_CURRENCIES = {"JPY", "KRW", "VND", "CLP", "ISK", "XOF", "XAF"}
# Currencies that carry three decimal places.
_THREE_DECIMAL_CURRENCIES = {"BHD", "KWD", "OMR", "TND", "IQD", "JOD"}


def currency_scale(currency: str) -> int:
    """Number of decimal places used to store/round amounts for a currency."""
    code = currency.upper()
    if code in _ZERO_DECIMAL_CURRENCIES:
        return 0
    if code in _THREE_DECIMAL_CURRENCIES:
        return 3
    return 2


def _quantum(scale: int) -> Decimal:
    if scale <= 0:
        return Decimal(1)
    return Decimal(1).scaleb(-scale)


def to_decimal(value: object) -> Decimal:
    """Coerce input into a Decimal, explicitly forbidding float inputs.

    Accepts Decimal, int, or str (e.g. "12.34"). A float is rejected because it
    cannot represent decimal fractions exactly and would silently corrupt money.
    """
    if isinstance(value, bool):  # bool is an int subclass; reject to avoid surprises
        raise TypeError("boolean is not a valid monetary value")
    if isinstance(value, Decimal):
        return value
    if isinstance(value, int):
        return Decimal(value)
    if isinstance(value, float):
        raise TypeError("float is not allowed for monetary values; use str or Decimal")
    if isinstance(value, str):
        try:
            return Decimal(value)
        except InvalidOperation as exc:  # pragma: no cover - defensive
            raise ValueError(f"invalid decimal string: {value!r}") from exc
    raise TypeError(f"unsupported monetary type: {type(value).__name__}")


def round_money(value: Decimal, currency: str) -> Decimal:
    """Quantize to the currency scale using ROUND_HALF_UP."""
    scale = currency_scale(currency)
    return to_decimal(value).quantize(_quantum(scale), rounding=ROUND_HALF_UP)


def round_rate(value: Decimal) -> Decimal:
    """Quantize an exchange rate to a fixed 8 decimal places."""
    return to_decimal(value).quantize(Decimal("0.00000001"), rounding=ROUND_HALF_UP)


ZERO = Decimal(0)
