"""Fixed-point decimal guarantees: no floats, correct rounding, scales."""
from decimal import Decimal

import pytest

from app.services.money import currency_scale, round_money, to_decimal


def test_float_input_is_rejected():
    with pytest.raises(TypeError):
        to_decimal(1.1)


def test_bool_input_is_rejected():
    with pytest.raises(TypeError):
        to_decimal(True)


def test_string_and_int_accepted():
    assert to_decimal("12.34") == Decimal("12.34")
    assert to_decimal(5) == Decimal("5")


def test_currency_scales():
    assert currency_scale("USD") == 2
    assert currency_scale("JPY") == 0
    assert currency_scale("BHD") == 3


def test_round_half_up():
    # 2.345 -> 2.35 (half up), 2.344 -> 2.34
    assert round_money(Decimal("2.345"), "USD") == Decimal("2.35")
    assert round_money(Decimal("2.344"), "USD") == Decimal("2.34")


def test_zero_decimal_currency_rounds_to_integer():
    assert round_money(Decimal("1234.56"), "JPY") == Decimal("1235")
