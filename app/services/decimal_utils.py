from decimal import ROUND_HALF_UP, Decimal, getcontext
from typing import Union

getcontext().prec = 28

ZERO = Decimal("0")
QUANTIZATION = Decimal("0.000001")
DISPLAY_QUANT = Decimal("0.01")


def D(value: Union[str, int, float, Decimal]) -> Decimal:
    if isinstance(value, float):
        raise TypeError(
            "Float values are forbidden. Use str or Decimal. "
            f"Got float: {value}"
        )
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


def round_money(value: Decimal, quant: Decimal = QUANTIZATION) -> Decimal:
    if not isinstance(value, Decimal):
        value = D(value)
    return value.quantize(quant, rounding=ROUND_HALF_UP)


def round_display(value: Decimal) -> Decimal:
    if not isinstance(value, Decimal):
        value = D(value)
    return value.quantize(DISPLAY_QUANT, rounding=ROUND_HALF_UP)


def safe_add(a: Decimal, b: Decimal) -> Decimal:
    return round_money(D(a) + D(b))


def safe_sub(a: Decimal, b: Decimal) -> Decimal:
    return round_money(D(a) - D(b))


def safe_mul(a: Decimal, b: Decimal) -> Decimal:
    return round_money(D(a) * D(b))


def safe_div(a: Decimal, b: Decimal) -> Decimal:
    if D(b) == ZERO:
        raise ZeroDivisionError("Division by zero")
    return round_money(D(a) / D(b))


def sum_rounded(values: list[Decimal]) -> tuple[Decimal, Decimal]:
    rounded = [round_money(v) for v in values]
    raw_total = sum((D(v) for v in values), ZERO)
    rounded_total = sum(rounded, ZERO)
    difference = round_money(raw_total - rounded_total)
    return round_money(rounded_total), difference


def percentage_of(amount: Decimal, percentage: Decimal) -> Decimal:
    return round_money(D(amount) * D(percentage) / D("100"))
