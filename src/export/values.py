"""How a stored text reads as a number or a date, and when it may not."""

from __future__ import annotations

import re
from datetime import date
from decimal import ROUND_HALF_UP, Context, Decimal

_NUMBER = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
# A spreadsheet's number keeps this many digits of any figure.
_DIGITS = 15
_ROUNDING = Context(prec=_DIGITS, rounding=ROUND_HALF_UP)
# Comfortably inside what a spreadsheet's number can hold.
_EXPONENT = 307
# Before this, spreadsheets disagree about which day a number is.
_FIRST_DATE = date(1900, 3, 1)


def is_number(text: str) -> bool:
    return _NUMBER.fullmatch(text) is not None


def as_number(text: str) -> int | float | None:
    """The number to put in a cell, rounded half up (away from zero, as the app
    rounds) to the 15 significant digits a spreadsheet keeps. None if ``text``
    is no number, or is one far beyond what a cell can hold.
    """
    if not is_number(text):
        return None
    number = _ROUNDING.plus(Decimal(text))
    if not number:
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
