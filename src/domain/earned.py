"""What was earned, dated: dividends and realised gains, and what they come to
in S$, each at the rate of its own day.

The one place that turns a ledger into income, so that the summary, the yearly
and history pages and the daily row cannot disagree.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from domain.conversion import RateBook
from domain.ledger import Txn, replay

_ZERO = Decimal(0)
Kind = Literal["dividends", "realised"]


@dataclass(frozen=True)
class Event:
    date: dt.date
    kind: Kind
    native: Decimal  # in the market's currency


@dataclass(frozen=True)
class Sum:
    native: Decimal
    base: Decimal | None  # in S$, unrounded; None without a rate
    at_latest: int  # how many of them the latest rate stood in for


def events(txns: Sequence[Txn]) -> list[Event]:
    """The dividends, sales and expiries of one instrument's ledger."""
    found = []
    for txn, before, after in replay(txns):
        if txn.type == "Sell":
            made = after.realised - before.realised
            found.append(Event(txn.date, "realised", made))
        elif txn.type == "Div":
            paid = after.dividends - before.dividends
            found.append(Event(txn.date, "dividends", paid))
    return found


def in_base(
    events: Sequence[Event], currency: str, book: RateBook
) -> tuple[Decimal, Decimal, int]:
    """A market's realised gain and dividends in S$, and how many of the entries
    the latest rate stood in for. For a currency that has a rate."""
    realised = add_up([e for e in events if e.kind == "realised"], currency, book)
    dividends = add_up([e for e in events if e.kind == "dividends"], currency, book)
    assert realised.base is not None  # noqa: S101 - the caller has its rate
    assert dividends.base is not None  # noqa: S101
    return realised.base, dividends.base, realised.at_latest + dividends.at_latest


def add_up(events: Sequence[Event], currency: str, book: RateBook) -> Sum:
    native, base, at_latest = _ZERO, _ZERO, 0
    rated = True
    for event in events:
        native += event.native
        found = book.on(currency, event.date)
        if found is None:
            rated = False
            continue
        base += event.native * found.rate
        at_latest += not found.of_the_day
    return Sum(native, base if rated else None, at_latest)
