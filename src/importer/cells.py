"""One cell's value as a number, a date or a label.

openpyxl gives floats; ``parse_number`` is where they become Decimals, by way
of ``str``, and no float goes any further.
"""

from __future__ import annotations

import datetime as dt
import re
from decimal import Decimal

from setup.money import MAX_INTEGER_DIGITS

# What a formula leaves behind when it fails, and the template's own word.
_ERRORS = frozenset(
    {
        "#n/a",
        "#ref!",
        "#div/0!",
        "#value!",
        "#name?",
        "#num!",
        "#null!",
        "#error!",
        "#spill!",
        "#calc!",
        "error",
    }
)
# Written in a cell to say there is no figure.
_NONE = frozenset({"", "-", "--"})
_NUMBER = re.compile(
    r"""(?P<sign>-)?
        (?P<currency>(?:S|US|NT)?\$)?
        (?P<inner>-)?
        (?P<digits>(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]*)?|\.[0-9]+)
        (?P<percent>%)?""",
    re.VERBOSE,
)
_DATE_FORMATS = ("%Y-%m-%d", "%d %b %Y", "%d %B %Y", "%d-%b-%Y")
_TIME = re.compile(r"[ T][0-9]{1,2}:[0-9]{2}(:[0-9]{2}(\.[0-9]+)?)?$")
_EARLIEST = dt.date(1900, 1, 1)
_LIMIT = Decimal(10) ** MAX_INTEGER_DIGITS
_LONGEST_CELL = 32_767


class CellError(ValueError):
    """A cell that holds something, and not what is wanted there."""


class _Uncached:
    """Stands for a formula that was saved without the value it came to."""


UNCACHED = _Uncached()
# To follow the name of what holds it; the caller ends the sentence.
UNSAVED = (
    "has a formula with no saved value. Open the file in Google Sheets or Excel, "
    "save it, and try again"
)


def is_blank(value: object) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def is_error(value: object) -> bool:
    return isinstance(value, str) and value.strip().casefold() in _ERRORS


def normalise_label(value: object) -> str:
    """Trimmed, with runs of spaces and line breaks made into one space."""
    return "" if value is None else " ".join(str(value).split())


def shown(value: object) -> str:
    """A cell's content, short enough to quote in a message."""
    text = normalise_label(value)
    return text if len(text) <= 40 else f"{text[:40]}…"


def _refuse(value: object, wanted: str) -> CellError:
    if value is UNCACHED:
        return CellError(UNSAVED)
    if is_error(value):
        return CellError(f"holds the error {shown(value)}")
    return CellError(f'holds "{shown(value)}", which is not {wanted}')


def parse_number(
    value: object, symbol: str | None = None, *, percent: bool = True
) -> Decimal | None:
    """A Decimal, or None for a cell that says there is no figure.

    With ``symbol``, text may carry that currency symbol or a plain "$", and no
    other. With ``percent`` False, a percentage is not a number.
    """
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int | float | str | Decimal):
        raise _refuse(value, "a number")
    if isinstance(value, str):
        # No spreadsheet's cell holds more; only a file made by hand has it.
        if len(value) > _LONGEST_CELL:
            raise _refuse(value, "a number the app can hold")
        number = _typed_number(value, symbol, percent)
        if number is None:
            return None
    else:
        number = Decimal(str(value))
    if not number.is_finite() or abs(number) >= _LIMIT:
        raise _refuse(value, "a number the app can hold")
    return number


def _typed_number(value: str, symbol: str | None, percent: bool) -> Decimal | None:
    """Text such as "$1,234.50", "($12.00)", "-$3" or "12%"."""
    text = value.strip().replace("−", "-").replace(" ", "")
    if text in _NONE:
        return None
    bracketed = text.startswith("(") and text.endswith(")")
    if bracketed:
        text = text[1:-1]
    found = _NUMBER.fullmatch(text)
    signs = 0 if not found else bool(found["sign"]) + bool(found["inner"])
    if not found or signs + bracketed > 1:
        raise _refuse(value, "a number")
    if symbol and found["currency"] not in (None, "$", symbol):
        raise _refuse(value, f"an amount in {symbol}")
    if not percent and found["percent"]:
        raise _refuse(value, "a plain number, without a percent sign")
    number = Decimal(found["digits"].replace(",", ""))
    if found["percent"]:
        number = number.scaleb(-2)
    return -number if signs or bracketed else number


def parse_date(value: object) -> dt.date | None:
    """A date, or None for a blank cell.

    A date written with slashes is refused: 02/01/2024 is a day in January to
    one reader and in February to another. So is a bare number.
    """
    if is_blank(value):
        return None
    if isinstance(value, dt.datetime):
        day = value.date()
    elif isinstance(value, dt.date):
        day = value
    elif isinstance(value, str):
        day = _typed_date(value)
    else:
        raise _refuse(value, "a date")
    if day < _EARLIEST:
        raise _refuse(value, "a date since 1900")
    return day


def _typed_date(value: str) -> dt.date:
    text = _TIME.sub("", " ".join(value.split()))
    for layout in _DATE_FORMATS:
        try:
            return dt.datetime.strptime(text, layout).date()
        except ValueError:
            continue
    raise _refuse(value, "a date such as 2024-01-31 or 31 Jan 2024")
