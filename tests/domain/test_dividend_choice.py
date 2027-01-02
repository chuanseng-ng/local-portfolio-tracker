"""The trailing twelve months, and which yearly dividend is used."""

import datetime as dt
from decimal import Decimal
from functools import partial

import pytest

from domain import pricing
from domain.pricing import (
    ChosenDividend,
    FeedDividend,
    trailing_dividend,
)
from feed.base import Payment

D = Decimal
TODAY = dt.date(2027, 1, 2)
choose_dividend = partial(pricing.choose_dividend, today=TODAY)


def pay(day: str, amount: str) -> Payment:
    return Payment(dt.date.fromisoformat(day), D(amount))


def test_the_window_is_after_a_year_ago_and_up_to_today() -> None:
    found = trailing_dividend(
        (
            pay("2026-01-02", "100"),  # exactly a year ago: out
            pay("2026-01-03", "1"),  # a day later: in
            pay("2027-01-02", "2"),  # today: in
            pay("2027-01-03", "400"),  # not yet: out
        ),
        TODAY,
    )
    assert found == FeedDividend(D(3), TODAY, 2)


def test_a_year_before_a_leap_day() -> None:
    found = trailing_dividend(
        (pay("2027-02-28", "5"), pay("2027-03-01", "7")), dt.date(2028, 2, 29)
    )
    assert found == FeedDividend(D(7), dt.date(2027, 3, 1), 1)


@pytest.mark.parametrize(
    ("amounts", "total"),
    [
        (["1.24"], "1.24"),
        (["0.1", "0.2"], "0.3"),
        (["0.31", "0.31", "0.31", "0.31"], "1.24"),
        (["0.1"] * 12, "1.2"),
        (["0.123456789012345678", "100000"], "100000.123456789012345678"),
    ],
)
def test_the_sum_is_exact(amounts: list[str], total: str) -> None:
    payments = tuple(
        pay(f"2026-{month:02}-15", amount)
        for month, amount in enumerate(amounts, start=1)
    )
    found = trailing_dividend(payments, TODAY)
    assert found.per_unit == D(total)
    assert found.count == len(amounts)
    assert found.date == payments[-1].date


def test_payments_in_any_order_are_dated_by_the_latest() -> None:
    found = trailing_dividend((pay("2026-11-12", "1"), pay("2026-02-01", "1")), TODAY)
    assert found.date == dt.date(2026, 11, 12)


@pytest.mark.parametrize("payments", [(), (Payment(dt.date(2020, 1, 1), D(1)),)])
def test_no_payments_in_the_window(payments: tuple[Payment, ...]) -> None:
    assert trailing_dividend(payments, TODAY) == FeedDividend(None, None, 0)


LATEST = dt.date(2026, 8, 15)
PAID = FeedDividend(D("0.30"), LATEST, 2)
NOTHING = FeedDividend(None, None, 0)
MINE = D("0.36")


def test_with_no_answer_from_the_feed_the_manual_figure() -> None:
    assert choose_dividend(MINE, None, None) == ChosenDividend(MINE, "manual")
    assert choose_dividend(None, None, None) == ChosenDividend(None, None)


@pytest.mark.parametrize(
    ("manual_date", "expected"),
    [
        (None, ChosenDividend(D("0.30"), "feed")),  # older than any feed figure
        (LATEST - dt.timedelta(days=1), ChosenDividend(D("0.30"), "feed")),
        (LATEST, ChosenDividend(MINE, "manual")),  # the same day
        (LATEST + dt.timedelta(days=1), ChosenDividend(MINE, "manual")),
    ],
)
def test_against_payments(
    manual_date: dt.date | None, expected: ChosenDividend
) -> None:
    assert choose_dividend(MINE, manual_date, PAID) == expected


def test_payments_and_no_manual_figure() -> None:
    assert choose_dividend(None, None, PAID) == ChosenDividend(D("0.30"), "feed")


def test_no_payments_falls_back_to_the_manual_figure_dated_or_not() -> None:
    for day in (None, dt.date(2000, 1, 1)):
        assert choose_dividend(MINE, day, NOTHING) == ChosenDividend(MINE, "manual")


def test_no_payments_and_no_manual_figure_is_nought() -> None:
    assert choose_dividend(None, None, NOTHING) == ChosenDividend(D(0), "feed")


def test_a_manual_nought_is_a_figure() -> None:
    assert choose_dividend(D(0), LATEST, PAID) == ChosenDividend(D(0), "manual")


@pytest.mark.parametrize(
    ("latest", "expected"),
    [
        (dt.date(2026, 1, 2), ChosenDividend(D("0.30"), "feed")),  # a year ago
        (dt.date(2026, 1, 1), ChosenDividend(MINE, "manual")),  # more than that
    ],
)
def test_a_feed_figure_more_than_a_year_old_is_not_used(
    latest: dt.date, expected: ChosenDividend
) -> None:
    assert choose_dividend(MINE, None, FeedDividend(D("0.30"), latest, 2)) == expected
