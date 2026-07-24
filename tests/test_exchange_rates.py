import pytest
from datetime import date
from app.services.currency import get_rate, convert_amount, create_rate, ExchangeRateNotFoundError
from app.services.decimal_utils import D


def test_get_same_currency(db_session):
    rate, version = get_rate(db_session, "USD", "USD", date(2026, 6, 15))
    assert rate == D("1")
    assert version == 0


def test_get_rate_exists(db_session):
    rate, version = get_rate(db_session, "USD", "CNY", date(2026, 6, 15))
    assert rate == D("7.240000")
    assert version == 1


def test_get_rate_reverse(db_session):
    rate, version = get_rate(db_session, "CNY", "USD", date(2026, 6, 15))
    assert rate == D("0.138122")


def test_get_rate_not_found(db_session):
    with pytest.raises(ExchangeRateNotFoundError):
        get_rate(db_session, "USD", "GBP", date(2025, 1, 1))


def test_convert_amount(db_session):
    converted, rate, version = convert_amount(
        db_session, D("1000"), "USD", "CNY", date(2026, 6, 15)
    )
    assert converted == D("7240.000000")
    assert rate == D("7.240000")
    assert version == 1


def test_convert_same_currency(db_session):
    converted, rate, version = convert_amount(
        db_session, D("500"), "USD", "USD", date(2026, 6, 15)
    )
    assert converted == D("500.000000")
    assert rate == D("1")


def test_create_new_version(db_session):
    create_rate(db_session, "USD", "CNY", D("7.300000"), date(2026, 7, 1))
    rate, version = get_rate(db_session, "USD", "CNY", date(2026, 7, 2))
    assert rate == D("7.300000")
    assert version == 2

    rate_old, ver_old = get_rate(db_session, "USD", "CNY", date(2026, 6, 30))
    assert rate_old == D("7.240000")
    assert ver_old == 1


def test_rate_version_selected_by_date(db_session):
    create_rate(db_session, "USD", "CNY", D("7.300000"), date(2026, 3, 1))
    r1, v1 = get_rate(db_session, "USD", "CNY", date(2026, 2, 1))
    assert v1 == 1
    r2, v2 = get_rate(db_session, "USD", "CNY", date(2026, 3, 2))
    assert v2 == 2
