from decimal import Decimal

import pytest

from app.services.money import MoneyError, extend, format_money, parse_money, to_minor


def test_parse_money_to_minor_units():
    assert parse_money("180.00", "USD") == 18000
    assert parse_money("0.07", "USD") == 7
    assert parse_money("1500", "JPY") == 1500
    assert parse_money("-12.5", "USD") == -1250


def test_no_binary_float_drift():
    # 0.1 + 0.2 != 0.3 in binary floating point; it must hold here.
    assert parse_money("0.10", "USD") + parse_money("0.20", "USD") == parse_money("0.30", "USD")


@pytest.mark.parametrize("raw", ["", "abc", "1,000.00", "$5.00", "1e3", "NaN", "Infinity", "1.2.3"])
def test_rejects_values_that_are_not_plain_decimals(raw):
    with pytest.raises(MoneyError):
        parse_money(raw, "USD")


def test_rejects_precision_the_currency_cannot_hold():
    with pytest.raises(MoneyError):
        parse_money("10.005", "USD")
    with pytest.raises(MoneyError):
        parse_money("10.5", "JPY")


def test_rejects_unknown_currency():
    with pytest.raises(MoneyError):
        to_minor(Decimal("1.00"), "XXX")


def test_extend_rounds_half_up():
    assert extend(Decimal("20"), 19500) == 390000
    assert extend(Decimal("0.5"), 5) == 3  # 2.5 -> 3
    assert extend(Decimal("1.5"), 333) == 500  # 499.5 -> 500


def test_format_money():
    assert format_money(123456, "USD") == "USD 1,234.56"
    assert format_money(1500, "JPY") == "JPY 1,500"
