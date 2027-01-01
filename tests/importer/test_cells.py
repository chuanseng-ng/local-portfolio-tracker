"""Reading one spreadsheet cell as a number, a date or a label."""

import datetime as dt
from decimal import Decimal

import pytest

from importer.cells import (
    CellError,
    is_blank,
    normalise_label,
    parse_date,
    parse_number,
)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (1.1, "1.1"),
        (0.1, "0.1"),
        (7, "7"),
        (-2.5, "-2.5"),
        ("12", "12"),
        (" 1,234.50 ", "1234.50"),
        ("$1,234.50", "1234.50"),
        ("S$ 2", "2"),
        ("US$3.5", "3.5"),
        ("NT$1,000", "1000"),
        ("(12.00)", "-12.00"),
        ("($12.00)", "-12.00"),
        ("-$3", "-3"),
        ("$-3", "-3"),
        ("−$3", "-3"),
        ("12%", "0.12"),
        ("-0.5%", "-0.005"),
        (1e-7, "1E-7"),
    ],
)
def test_numbers(value: object, expected: str) -> None:
    number = parse_number(value)
    assert number is not None
    assert number == Decimal(expected)


@pytest.mark.parametrize("value", [None, "", "   ", "--", "-", " -- "])
def test_blank_numbers(value: object) -> None:
    assert parse_number(value) is None


@pytest.mark.parametrize(
    "value",
    [
        "#N/A",
        "#REF!",
        "#DIV/0!",
        "#VALUE!",
        "#NAME?",
        "Error",
        "#ERROR!",
        "abc",
        "1,5",
        "12,34.5",
        "(-3)",
        "1e5",
        "NaN",
        "Infinity",
        float("nan"),
        float("inf"),
        1e13,
        True,
        dt.date(2024, 1, 2),
    ],
)
def test_what_is_not_a_number(value: object) -> None:
    with pytest.raises(CellError):
        parse_number(value)


@pytest.mark.parametrize(
    "value",
    [
        dt.datetime(2024, 1, 2, 13, 45),
        dt.date(2024, 1, 2),
        "2024-01-02",
        " 2024-01-02 ",
        "2024-01-02 13:45:00",
        "2 Jan 2024",
        "02 January 2024",
        "2-Jan-2024",
    ],
)
def test_dates(value: object) -> None:
    assert parse_date(value) == dt.date(2024, 1, 2)


@pytest.mark.parametrize("value", [None, "", "  "])
def test_blank_dates(value: object) -> None:
    assert parse_date(value) is None


@pytest.mark.parametrize(
    "value",
    [
        "02/01/2024",
        "25/01/2024",
        "Jan 2024",
        "31 Feb 2024",
        "#REF!",
        "Error",
        45000,
        45000.0,
        dt.time(12, 0),
        dt.date(1899, 12, 30),
    ],
)
def test_what_is_not_a_date(value: object) -> None:
    with pytest.raises(CellError):
        parse_date(value)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("  Unlisted\nSecurities ", "Unlisted Securities"),
        ("Current\r\n  Amount", "Current Amount"),
        (None, ""),
        (12, "12"),
    ],
)
def test_labels(value: object, expected: str) -> None:
    assert normalise_label(value) == expected


def test_blankness() -> None:
    assert is_blank(None)
    assert is_blank(" \n ")
    assert not is_blank(0)
    assert not is_blank("Error")
