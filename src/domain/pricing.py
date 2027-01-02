"""Which price a holding is valued with, and bringing an older one into line
with the units held today."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Literal

from domain.ledger import Txn


@dataclass(frozen=True)
class Price:
    """One of an instrument's prices, per present-day unit."""

    source: Literal["manual", "feed"]
    amount: Decimal
    date: date | None
    split_adjusted: bool


def choose_price(
    manual: Price | None, feed: Price | None
) -> tuple[Price | None, Price | None]:
    """The price to use, and the other one, which is not used.

    The one dated later wins, and the manual price on the same day. A price
    without a date is taken to be current.
    """
    if manual is None:
        return feed, None
    if feed and feed.date and manual.date and feed.date > manual.date:
        return feed, manual
    return manual, feed


def adjust_price_for_splits(
    price: Decimal,
    price_date: date | None,
    txns: Sequence[Txn],
) -> tuple[Decimal, bool]:
    """The price per present-day unit, and whether any split changed it.

    A price is divided by the ratios of the splits dated after it, and one
    without a date is taken to be current. A price of a split's own day is
    already quoted per post-split unit, whether it was typed that day or is
    that day's closing price from a feed, so it is left as it is.
    """
    ratio = Decimal(1)
    if price_date is not None:
        for txn in txns:
            if txn.type != "Split" or not txn.split_ratio:
                continue
            if txn.date > price_date:
                ratio *= txn.split_ratio
    if ratio == 1:
        return price, False
    return price / ratio, True
