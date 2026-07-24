import pytest
from decimal import Decimal, ROUND_HALF_UP
from app.services.decimal_utils import (
    D,
    round_money,
    safe_add,
    safe_sub,
    safe_mul,
    safe_div,
    sum_rounded,
    percentage_of,
    ZERO,
    QUANTIZATION,
)


def test_d_rejects_float():
    with pytest.raises(TypeError, match="Float values are forbidden"):
        D(0.1)
    with pytest.raises(TypeError):
        D(1.5)


def test_d_accepts_str_int_decimal():
    assert D("0.1") == Decimal("0.1")
    assert D(100) == Decimal("100")
    assert D(Decimal("0.000001")) == Decimal("0.000001")


def test_round_money_half_up():
    assert round_money(D("0.1234564")) == D("0.123456")
    assert round_money(D("0.1234565")) == D("0.123457")
    assert round_money(D("0.0000005")) == D("0.000001")


def test_safe_add_sub_mul_div():
    assert safe_add(D("10.00"), D("20.50")) == D("30.500000")
    assert safe_sub(D("100.00"), D("30.50")) == D("69.500000")
    assert safe_mul(D("10.00"), D("3.5")) == D("35.000000")
    assert safe_div(D("100.00"), D("3")) == D("33.333333")


def test_safe_div_by_zero():
    with pytest.raises(ZeroDivisionError):
        safe_div(D("100"), ZERO)


def test_sum_rounded_tracks_difference():
    values = [D("0.003"), D("0.003"), D("0.003")]
    total, diff = sum_rounded(values)
    assert total == D("0.009")
    assert diff == ZERO

    values2 = [D("0.0005"), D("0.0005"), D("0.0005")]
    total2, diff2 = sum_rounded(values2)
    assert total2 == D("0.003")
    assert diff2 == D("-0.001500") or diff2 == round_money(D("0.0015") - D("0.003"))


def test_percentage_of():
    assert percentage_of(D("1000"), D("10")) == D("100.000000")
    assert percentage_of(D("500.50"), D("5.5")) == D("27.527500")


def test_no_float_precision_issues():
    a = D("0.1")
    b = D("0.2")
    assert safe_add(a, b) == D("0.300000")
    assert a + b == D("0.3")
