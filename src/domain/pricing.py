"""Which price a holding is valued with, which yearly dividend is expected of
it, and bringing an older price into line with the units held today."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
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


def _a_year_before(today: date) -> date:
    try:
        return today.replace(year=today.year - 1)
    except ValueError:  # 29 February
        return today.replace(year=today.year - 1, day=28)


def last_twelve_months(payments: Sequence[Payment], today: date) -> list[Payment]:
    """The payments dated after a year before ``today``, up to ``today``."""
    start = _a_year_before(today)
    return [payment for payment in payments if start < payment.date <= today]


def trailing_dividend(payments: Sequence[Payment], today: date) -> FeedDividend:
    """The sum of the last twelve months' payments, all in one currency."""
    paid = last_twelve_months(payments, today)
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
    # What the feed shows as of today, whichever figure is used.
    feed: FeedDividend | None = field(default=None, compare=False)


def choose_dividend(
    manual: Decimal | None,
    manual_date: date | None,
    feed: FeedDividend | None,
    *,
    today: date,
) -> ChosenDividend:
    """Which yearly dividend per unit to expect.

    The owner's figure holds until the feed has a payment dated after the day
    it was typed; one with no date is older than any payment. Where the feed
    shows no payments, or has never answered, theirs is used whatever its date.
    A feed figure whose latest payment is over a year old shows none.
    """
    if feed and feed.date and feed.date < _a_year_before(today):
        feed = FeedDividend(None, None, 0)
    paid = feed.per_unit if feed else None
    latest = feed.date if feed else None
    if (
        paid is not None
        and latest is not None
        and (manual is None or manual_date is None or manual_date < latest)
    ):
        return ChosenDividend(paid, "feed", feed)
    if manual is not None:
        return ChosenDividend(manual, "manual", feed)
    if feed is None:
        return ChosenDividend(None, None)
    return ChosenDividend(Decimal(0), "feed", feed)


def adjust_price_for_splits(
    price: Decimal,
    price_date: date | None,
    txns: Sequence[Txn],
) -> tuple[Decimal, bool]:
    """The price per present-day unit, and whether any split changed it. A yearly
    dividend per unit is brought up to date the same way.

    A price is divided by the ratios of the splits dated after it, and one
    without a date is taken to be current. A price of a split's own day is
    already quoted per post-split unit, whether it was typed that day or is
    that day's closing price from a feed, so it is left as it is.
    """
    # The terms are multiplied up and divided once, so that a 1-for-3 split,
    # whose ratio does not come out, adds no error of its own.
    new = old = Decimal(1)
    if price_date is not None:
        for txn in txns:
            if txn.type != "Split" or not txn.split_ratio:
                continue
            if txn.date <= price_date:
                continue
            if txn.split_new and txn.split_old:
                new, old = new * txn.split_new, old * txn.split_old
            else:
                new *= txn.split_ratio
    if new == old:
        return price, False
    return price * old / new, True
