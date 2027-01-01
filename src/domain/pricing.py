"""Bringing an older price into line with the units held today."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from decimal import Decimal

from domain.ledger import Txn


def adjust_price_for_splits(
    price: Decimal, price_date: date | None, txns: Sequence[Txn]
) -> tuple[Decimal, bool]:
    """The price per present-day unit, and whether any split changed it.

    A price is divided by the ratios of the splits dated after it. One of the
    split's own day is taken to be quoted after it, and one without a date to
    be current.
    """
    ratio = Decimal(1)
    if price_date is not None:
        for txn in txns:
            if txn.type == "Split" and txn.split_ratio and txn.date > price_date:
                ratio *= txn.split_ratio
    if ratio == 1:
        return price, False
    return price / ratio, True
