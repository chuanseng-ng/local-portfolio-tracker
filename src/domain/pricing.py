"""Which price a holding is valued with, which yearly dividend is expected of
it, and bringing an older price into line with the units held today."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, localcontext
from typing import Literal

from domain.ledger import Txn
from feed.base import Payment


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


@dataclass(frozen=True)
class FeedDividend:
    """What the feed last said of the twelve months before it was asked."""

    per_unit: Decimal | None  # their sum; None when there were no payments
    date: date | None  # of the latest of them
    count: int


def trailing_dividend(payments: Sequence[Payment], today: date) -> FeedDividend:
    """The payments dated after a year before ``today``, up to ``today``."""
    try:
        start = today.replace(year=today.year - 1)
    except ValueError:  # 29 February
        start = today.replace(year=today.year - 1, day=28)
    paid = [payment for payment in payments if start < payment.date <= today]
    if not paid:
        return FeedDividend(None, None, 0)
    with localcontext(prec=60):  # the sum is exact
        total = sum((payment.amount for payment in paid), Decimal(0))
    return FeedDividend(total, max(payment.date for payment in paid), len(paid))


@dataclass(frozen=True)
class ChosenDividend:
    """The yearly dividend per unit in use, and whose figure it is."""

    per_unit: Decimal | None
    source: Literal["manual", "feed"] | None


def choose_dividend(
    manual: Decimal | None, manual_date: date | None, feed: FeedDividend | None
) -> ChosenDividend:
    """Which yearly dividend per unit to expect.

    The owner's figure holds until the feed has a payment dated after the day
    it was typed; one with no date is older than any payment. Where the feed
    shows no payments, or has never answered, theirs is used whatever its date.
    """
    paid = feed.per_unit if feed else None
    latest = feed.date if feed else None
    if (
        paid is not None
        and latest is not None
        and (manual is None or manual_date is None or manual_date < latest)
    ):
        return ChosenDividend(paid, "feed")
    if manual is not None:
        return ChosenDividend(manual, "manual")
    if feed is None:
        return ChosenDividend(None, None)
    return ChosenDividend(Decimal(0), "feed")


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
