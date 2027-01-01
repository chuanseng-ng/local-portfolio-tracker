"""Parsing and display formatting of decimals."""

from decimal import Decimal as D

import pytest

from setup.money import (
    fmt_money,
    fmt_pct,
    fmt_price,
    fmt_share,
    fmt_units,
    parse_decimal,
    trend,
)


def test_fmt_money_negative_and_grouping() -> None:
    assert fmt_money(D("-1234.5"), "S$") == "−S$ 1,234.50"


@pytest.mark.parametrize(
    ("amount", "expected"),
    [
        ("1234.5", "US$ 1,234.50"),
        ("2.005", "US$ 2.01"),
        ("-13.745", "−US$ 13.75"),
        ("-0.004", "US$ 0.00"),
        ("0", "US$ 0.00"),
    ],
)
def test_fmt_money_rounds_half_up(amount: str, expected: str) -> None:
    assert fmt_money(D(amount), "US$") == expected


@pytest.mark.parametrize(
    ("price", "expected"),
    [
        ("2", "2.00"),
        ("0.715", "0.715"),
        ("1.23455", "1.2346"),
        ("1234.5000", "1,234.50"),
    ],
)
def test_fmt_price(price: str, expected: str) -> None:
    assert fmt_price(D(price)) == expected


@pytest.mark.parametrize(
    ("units", "expected"),
    [
        ("1000", "1,000"),
        ("1E+3", "1,000"),
        ("13.99510000", "13.9951"),
        ("0.123456785", "0.12345679"),
        ("0.00000000", "0"),
    ],
)
def test_fmt_units(units: str, expected: str) -> None:
    assert fmt_units(D(units)) == expected


@pytest.mark.parametrize(
    ("ratio", "expected"),
    [
        (D("0.0344"), "+3.44%"),
        (D("-0.0613"), "−6.13%"),
        (D("0"), "0.00%"),
        (D("-0.000001"), "0.00%"),
        (None, "–"),
    ],
)
def test_fmt_pct(ratio: D | None, expected: str) -> None:
    assert fmt_pct(ratio) == expected


def test_formatters_never_raise_for_huge_figures() -> None:
    assert fmt_units(D("1e20")) == "100" + ",000" * 6
    assert fmt_money(D("1e26"), "S$") == "S$ 100" + ",000" * 8 + ".00"
    assert fmt_price(D("-1e30")) == "−1" + ",000" * 10 + ".00"
    assert fmt_pct(D("1e24")) == "+100" + ",000" * 8 + ".00%"
    long = "123456789012345678901234567890.125"
    assert fmt_money(D(long), "S$") == "S$ 123,456,789,012,345,678,901,234,567,890.13"
    assert fmt_money(D("1E-999999999"), "S$") == "S$ 0.00"


@pytest.mark.parametrize(
    ("ratio", "expected"),
    [(D("0.7869"), "78.69%"), (D("0"), "0.00%"), (D("-0.01"), "−1.00%"), (None, "–")],
)
def test_fmt_share_has_no_plus_sign(ratio: D | None, expected: str) -> None:
    assert fmt_share(ratio) == expected


@pytest.mark.parametrize(
    ("amount", "expected"),
    [("0.005", "gain"), ("-0.005", "loss"), ("0.004", "flat"), ("-0.004", "flat")],
)
def test_trend_follows_the_rounded_figure(amount: str, expected: str) -> None:
    assert trend(D(amount)) == expected


def test_parse_decimal_accepts_plain_numbers() -> None:
    assert parse_decimal(" 13.9951 ", max_dp=8) == D("13.9951")
    assert parse_decimal("0", max_dp=2, allow_zero=True) == D("0")
    # Trailing zeros are not extra precision.
    assert parse_decimal("1.500000000", max_dp=8) == D("1.5")


@pytest.mark.parametrize(
    ("text", "allow_zero", "message"),
    [
        ("", False, "Enter a number"),
        ("abc", False, "Enter a number"),
        ("NaN", False, "Enter a number"),
        ("Infinity", False, "Enter a number"),
        ("1e5", False, "Enter a number"),
        ("1,000", False, "Enter a number"),
        ("-1", False, "Must be more than 0"),
        ("0", False, "Must be more than 0"),
        ("-1", True, "Must be 0 or more"),
        ("1.123456789", False, "At most 8 decimal places"),
        ("1000000000000", False, "Number is too large"),
    ],
)
def test_parse_decimal_messages(text: str, allow_zero: bool, message: str) -> None:
    with pytest.raises(ValueError, match=f"^{message}$"):
        parse_decimal(text, max_dp=8, allow_zero=allow_zero)
