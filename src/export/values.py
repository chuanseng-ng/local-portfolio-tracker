"""How a stored text reads as a number or a date, and when it may not."""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal

_NUMBER = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
# A spreadsheet's number keeps this many digits of any figure.
_DIGITS = 15
# Comfortably inside what a spreadsheet's number can hold.
_EXPONENT = 307
# Before this, spreadsheets disagree about which day a number is.
_FIRST_DATE = date(1900, 3, 1)


def is_number(text: str) -> bool:
    return _NUMBER.fullmatch(text) is not None


def as_number(text: str) -> int | float | None:
    """The number to put in a cell; None if that would not be exactly ``text``."""
    if not is_number(text):
        return None
    number = Decimal(text)
    digits = "".join(map(str, number.as_tuple().digits)).strip("0")
    if len(digits) > _DIGITS:
        return None
    if not digits:
        return 0
    if abs(number.adjusted()) > _EXPONENT:
        return None
    # A float of at most 15 digits reads back as the same digits.
    if number.adjusted() < _DIGITS and number == number.to_integral_value():
        return int(number)
    return float(number)


def as_date(text: str) -> date | None:
    try:
        day = date.fromisoformat(text)
    except ValueError:
        return None
    return day if day >= _FIRST_DATE else None
