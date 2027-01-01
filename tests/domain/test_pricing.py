"""Prices recorded before a split. All figures here are invented."""

from datetime import date
from decimal import Decimal
from typing import Literal

from domain.ledger import Txn, compute_position
from domain.pricing import adjust_price_for_splits

D = Decimal


def txn(
    kind: Literal["Buy", "Split"], day: str, units: str = "0", ratio: str | None = None
) -> Txn:
    return Txn(
        None,
        date.fromisoformat(day),
        kind,
        D(units),
        D("300") if kind == "Buy" else D(0),
        D(0),
        None if ratio is None else D(ratio),
    )


def test_price_from_before_a_split_is_divided_by_its_ratio() -> None:
    history = [txn("Buy", "2024-01-02", "10"), txn("Split", "2024-03-02", ratio="4")]
    price, adjusted = adjust_price_for_splits(D("400"), date(2024, 3, 1), history)
    assert (price, adjusted) == (D("100"), True)
    assert compute_position(history).units * price == D("4000")


def test_price_of_the_split_day_or_later_is_left_alone() -> None:
    history = [txn("Split", "2024-03-02", ratio="4")]
    for day in (date(2024, 3, 2), date(2024, 3, 3)):
        assert adjust_price_for_splits(D("100"), day, history) == (D("100"), False)


def test_a_feed_price_of_the_split_day_is_from_before_it() -> None:
    history = [txn("Split", "2024-03-02", ratio="4")]
    found = adjust_price_for_splits(
        D("400"), date(2024, 3, 2), history, same_day_is_after=False
    )
    assert found == (D("100"), True)
    later = adjust_price_for_splits(
        D("100"), date(2024, 3, 3), history, same_day_is_after=False
    )
    assert later == (D("100"), False)


def test_every_later_split_counts() -> None:
    history = [
        txn("Split", "2023-01-01", ratio="5"),  # before the price
        txn("Split", "2024-03-02", ratio="4"),
        txn("Split", "2024-04-02", ratio="0.5"),
    ]
    assert adjust_price_for_splits(D("400"), date(2024, 1, 1), history) == (
        D("200"),
        True,
    )


def test_price_without_a_date_counts_as_current() -> None:
    history = [txn("Split", "2024-03-02", ratio="4")]
    assert adjust_price_for_splits(D("400"), None, history) == (D("400"), False)
