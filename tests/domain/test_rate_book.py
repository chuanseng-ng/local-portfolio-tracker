"""Which rate a dated amount is converted at. All figures invented."""

import datetime as dt
from decimal import Decimal

from domain.conversion import DayRate, RateBook
from domain.earned import Event, Sum, add_up, events
from domain.ledger import Txn

D = Decimal
# A Friday, and the latest rate a month later.
FRIDAY = dt.date(2025, 6, 6)
LATEST = dt.date(2025, 7, 7)
BOOK = RateBook({"USD": [(FRIDAY, D("1.35")), (LATEST, D("1.30"))]})


def later(days: int) -> dt.date:
    return FRIDAY + dt.timedelta(days=days)


def test_the_rate_of_the_day_itself() -> None:
    assert BOOK.on("USD", FRIDAY) == DayRate(D("1.35"), FRIDAY, True)


def test_a_weekend_takes_the_last_one_before() -> None:
    assert BOOK.on("USD", later(2)) == DayRate(D("1.35"), FRIDAY, True)


def test_a_rate_seven_days_old_still_serves() -> None:
    assert BOOK.on("USD", later(7)) == DayRate(D("1.35"), FRIDAY, True)


def test_eight_days_old_does_not_and_the_latest_stands_in() -> None:
    assert BOOK.on("USD", later(8)) == DayRate(D("1.30"), LATEST, False)


def test_never_a_rate_from_after_the_day_but_as_that_stand_in() -> None:
    assert BOOK.on("USD", later(-1)) == DayRate(D("1.30"), LATEST, False)


def test_a_currency_with_no_rate_has_none() -> None:
    assert BOOK.on("GBP", FRIDAY) is None
    assert RateBook({"GBP": []}).on("GBP", FRIDAY) is None


def test_the_base_currency_needs_none() -> None:
    assert BOOK.on("SGD", FRIDAY) == DayRate(D(1), None, True)


def test_events_are_the_dividends_and_sales_of_a_ledger() -> None:
    def txn(kind: str, day: str, units: str, price: str) -> Txn:
        when = dt.date.fromisoformat(day)
        return Txn(None, when, kind, D(units), D(price), D(0), None)  # type: ignore[arg-type]

    history = [
        txn("Buy", "2025-01-02", "10", "5"),
        txn("Div", "2025-06-06", "10", "0.5"),
        txn("Sell", "2025-07-07", "4", "8"),
    ]
    assert events(history) == [
        Event(FRIDAY, "dividends", D("5.0")),
        Event(LATEST, "realised", D(12)),
    ]


def test_adding_up_takes_each_event_at_its_own_rate() -> None:
    found = [
        Event(FRIDAY, "dividends", D(100)),  # 1.35: 135
        Event(LATEST, "dividends", D(10)),  # 1.30: 13
        Event(later(-30), "dividends", D(1)),  # none then: 1.30
    ]
    assert add_up(found, "USD", BOOK) == Sum(D(111), D("149.30"), 1)


def test_adding_up_without_a_rate_has_no_base_sum() -> None:
    found = [Event(FRIDAY, "realised", D(3))]
    assert add_up(found, "GBP", BOOK) == Sum(D(3), None, 0)
    assert add_up([], "GBP", BOOK) == Sum(D(0), D(0), 0)
