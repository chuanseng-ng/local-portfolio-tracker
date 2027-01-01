"""Bringing an older price into line with the units held today."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from decimal import Decimal

from domain.ledger import Txn


def adjust_price_for_splits(
    price: Decimal,
    price_date: date | None,
    txns: Sequence[Txn],
    *,
    same_day_is_after: bool = True,
) -> tuple[Decimal, bool]:
    """The price per present-day unit, and whether any split changed it.

    A price is divided by the ratios of the splits dated after it, and one
    without a date is taken to be current. A price of a split's own day is
    quoted after it when ``same_day_is_after``: so for a manual price, which
    typed on that day is the new one, but not for a feed price.
    """
    ratio = Decimal(1)
    if price_date is not None:
        for txn in txns:
            if txn.type != "Split" or not txn.split_ratio:
                continue
            same_day = txn.date == price_date
            if txn.date > price_date or (same_day and not same_day_is_after):
                ratio *= txn.split_ratio
    if ratio == 1:
        return price, False
    return price / ratio, True
