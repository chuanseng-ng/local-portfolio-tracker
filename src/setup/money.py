"""Reading decimals from user input and formatting them for display.

Values are only ever rounded here (half up), never while being calculated.
"""

from __future__ import annotations

import re
from decimal import (
    MAX_EMAX,
    MAX_PREC,
    MIN_EMIN,
    ROUND_HALF_UP,
    Context,
    Decimal,
    localcontext,
)
from typing import Literal

# U+2212, which lines up with "+" in tabular figures.
MINUS = "−"

# Keeps products of two inputs well inside what Decimal holds exactly.
MAX_INTEGER_DIGITS = 12

TOO_FINE_FOR_CENTS = "Enter at most 2 decimal places."

_NUMBER = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)")
# A number with its thousands in threes.
_GROUPED = re.compile(r"[+-]?[0-9]{1,3}(?:,[0-9]{3})+(?:\.[0-9]*)?")

# For formatting only: no figure is too long or too large to be shown.
_WIDE = Context(prec=MAX_PREC, Emax=MAX_EMAX, Emin=MIN_EMIN)


def as_typed(text: str, symbol: str = "") -> str:
    """Typed text without what the app itself prints around a number: its
    thousands separators, and ``symbol`` in front. Anything else stays, for
    ``parse_decimal`` to refuse.
    """
    cleaned = text.strip()
    sign = ""
    if cleaned.startswith(("-", MINUS)):
        sign, cleaned = "-", cleaned[1:]
    if symbol:
        cleaned = cleaned.removeprefix(symbol).lstrip()
    if _GROUPED.fullmatch(cleaned):
        cleaned = cleaned.replace(",", "")
    return sign + cleaned


def parse_decimal(text: str, *, max_dp: int, allow_zero: bool = False) -> Decimal:
    """Turn typed text into a non-negative Decimal.

    Raises ValueError with a message that can be shown next to the field.
    """
    cleaned = text.strip()
    if not _NUMBER.fullmatch(cleaned):
        raise ValueError("Enter a number")
    number = Decimal(cleaned)
    if allow_zero and number < 0:
        raise ValueError("Must be 0 or more")
    if not allow_zero and number <= 0:
        raise ValueError("Must be more than 0")
    whole, _, fraction = cleaned.lstrip("+-").partition(".")
    if len(whole.lstrip("0")) > MAX_INTEGER_DIGITS:
        raise ValueError("Number is too large")
    if len(fraction.rstrip("0")) > max_dp:
        # Money typed to the cent has a sentence of its own.
        raise ValueError(
            TOO_FINE_FOR_CENTS if max_dp == 2 else f"At most {max_dp} decimal places"
        )
    return number


def _round(number: Decimal, places: int) -> Decimal:
    return number.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)


def _grouped(number: Decimal, min_dp: int) -> str:
    """Format the size of ``number`` with separators, dropping spare zeros."""
    whole, _, fraction = f"{abs(number):,f}".partition(".")
    fraction = fraction.rstrip("0").ljust(min_dp, "0")
    return f"{whole}.{fraction}" if fraction else whole


def _sign(number: Decimal) -> str:
    # Not is_signed(): a figure that rounds to zero must not read "−0.00".
    return MINUS if number < 0 else ""


def fmt_money(amount: Decimal, symbol: str) -> str:
    """Two decimal places with its currency, for example "−S$ 13.75"."""
    with localcontext(_WIDE):
        rounded = _round(amount, 2)
        return f"{_sign(rounded)}{symbol} {_grouped(rounded, 2)}"


def fmt_axis(amount: Decimal, symbol: str) -> str:
    """A figure, short, for a chart's axis: "S$ 150k". It is approximate, to
    three decimal places at most; the tables carry the exact figures."""
    with localcontext(_WIDE):
        size, unit = abs(amount), ""
        for threshold, letter in ((Decimal(1_000_000), "m"), (Decimal(1000), "k")):
            if size >= threshold:
                size, unit = size / threshold, letter
                break
        rounded = _round(size, 3)
        sign = _sign(amount) if rounded else ""
        return f"{sign}{symbol} {_grouped(rounded, 0)}{unit}"


def fmt_price(price: Decimal) -> str:
    """Two to four decimal places."""
    with localcontext(_WIDE):
        rounded = _round(price, 4)
        return f"{_sign(rounded)}{_grouped(rounded, 2)}"


def fmt_units(units: Decimal) -> str:
    """Up to eight decimal places, without trailing zeros."""
    with localcontext(_WIDE):
        rounded = _round(units, 8)
        return f"{_sign(rounded)}{_grouped(rounded, 0)}"


def shown_gain(value: Decimal, cost: Decimal) -> Decimal:
    """The unrealised figure to show beside a value and a cost: the difference
    of the two as they are shown, so that the three always agree to the cent.
    """
    with localcontext(_WIDE):
        return _round(value, 2) - _round(cost, 2)


def trend(amount: Decimal) -> Literal["gain", "loss", "flat"]:
    """Which way a money figure points, judged as it is shown (to 2 places)."""
    with localcontext(_WIDE):
        rounded = _round(amount, 2)
    if rounded > 0:
        return "gain"
    return "loss" if rounded < 0 else "flat"


def fmt_share(ratio: Decimal | None) -> str:
    """A ratio that is a part or a yield: a percentage without the "+"."""
    return fmt_pct(ratio).removeprefix("+")


def fmt_pct(ratio: Decimal | None) -> str:
    """A ratio as a signed percentage; "–" when there is none."""
    if ratio is None:
        return "–"
    with localcontext(_WIDE):
        percent = _round(ratio * 100, 2)
        sign = "+" if percent > 0 else _sign(percent)
        return f"{sign}{_grouped(percent, 2)}%"
