"""A refresh fetches the rate of a currency that only a dividend is paid in.
All names invented."""

import datetime as dt
import sqlite3
from decimal import Decimal

import pytest
from tests.domain.test_dividend_refresh import (
    AUGUST,
    NOVEMBER,
    TODAY,
    add,
    conn,
    now,
    quote,
    stored,
)

from domain import refresh
from domain.ledger import Txn
from domain.pricing import FeedDividend
from domain.refresh import RefreshResult, refresh_prices
from feed.base import FeedUnavailable, Payment, Quote
from feed.fake import FakeFeed
from repository import instruments, prices, transactions
from repository.feed_state import Kind

__all__ = ["conn", "now"]  # fixtures

D = Decimal
EUR = (Payment(AUGUST, D("0.1"), "EUR"), Payment(NOVEMBER, D("0.2"), "EUR"))
EUR_SGD = Quote("EURSGD=X", "EUR/SGD", "SGD", D("1.50"), TODAY)
BOTH: list[Kind] = ["daily", "manual"]


def hold(conn: sqlite3.Connection, instrument_id: int, sold: bool = False) -> None:
    day = dt.date(2024, 1, 2)
    zero = D(0)
    bought = Txn(None, day, "Buy", D(100), D(3), zero, None)
    transactions.insert(conn, instrument_id, bought, None)
    if sold:
        gone = Txn(None, day, "Sell", D(100), D(3), zero, None)
        transactions.insert(conn, instrument_id, gone, None)
    conn.commit()


def run(
    conn: sqlite3.Connection, *found: Quote, kind: Kind = "daily"
) -> tuple[RefreshResult, list[str]]:
    feed = FakeFeed({q.symbol: q for q in found})
    return refresh_prices(conn, feed, TODAY, kind), feed.calls


@pytest.mark.parametrize("kind", BOTH)
def test_the_rate_is_fetched_in_the_first_refresh_and_converts(
    conn: sqlite3.Connection, kind: Kind
) -> None:
    new_id = add(conn)
    hold(conn, new_id)
    result, calls = run(conn, quote(EUR), EUR_SGD, kind=kind)
    assert calls == ["HERON.SI", "EURSGD=X"]
    # 0.3 × 1.50
    assert stored(conn, new_id) == FeedDividend(D("0.45"), NOVEMBER, 2)
    assert (result.rates_updated, result.rates_failed) == (1, ())
    assert prices.latest_rate(conn, "EUR-SGD") == (D("1.50"), TODAY)


@pytest.mark.parametrize("kind", BOTH)
def test_a_rate_that_cannot_be_had_is_said_and_stores_nothing(
    conn: sqlite3.Connection, kind: Kind
) -> None:
    new_id = add(conn)
    hold(conn, new_id)
    result, calls = run(conn, quote(EUR), kind=kind)
    assert calls == ["HERON.SI", "EURSGD=X"]
    assert result.rates_failed == ("EUR-SGD",)
    assert (result.updated, result.failed) == (1, ())
    assert stored(conn, new_id) is None


def test_a_failed_rate_falls_back_to_a_recent_one(conn: sqlite3.Connection) -> None:
    new_id = add(conn)
    hold(conn, new_id)
    prices.set_rate(conn, "EUR-SGD", TODAY - dt.timedelta(days=2), D("1.40"))
    conn.commit()
    result, _ = run(conn, quote(EUR))
    assert result.rates_failed == ("EUR-SGD",)
    assert stored(conn, new_id) == FeedDividend(D("0.42"), NOVEMBER, 2)


@pytest.mark.parametrize("answer", [True, False])
def test_one_request_a_run_however_many_pay_in_it(
    conn: sqlite3.Connection, answer: bool
) -> None:
    for ticker in ("HERON.SI", "IBIS.SI"):
        hold(conn, add(conn, ticker))
    ibis = Quote("IBIS.SI", "Ibis Yard", "SGD", D(4), TODAY, EUR)
    found = [quote(EUR), ibis] + ([EUR_SGD] if answer else [])
    result, calls = run(conn, *found)
    assert calls.count("EURSGD=X") == 1
    assert len(result.rates_failed) == (0 if answer else 1)


def test_a_rate_already_fetched_for_a_market_is_not_asked_again(
    conn: sqlite3.Connection,
) -> None:
    hold(conn, add(conn))
    instruments.create(conn, name="Cobalt", market_code="USD", category="Growth")
    conn.commit()
    usd = Quote("USDSGD=X", "USD/SGD", "SGD", D("1.30"), TODAY)
    paid = (Payment(NOVEMBER, D("0.2"), "USD"),)
    _, calls = run(conn, quote(paid), usd)
    assert calls == ["USDSGD=X", "HERON.SI"]


@pytest.mark.parametrize(
    "paid",
    [
        None,
        (),
        (Payment(NOVEMBER, D("0.2")),),
        (Payment(NOVEMBER, D("0.2"), "SGD"),),
        # Over a year old, so not counted.
        (Payment(dt.date(2025, 8, 15), D("0.2"), "EUR"),),
    ],
)
def test_no_request_when_nothing_needs_one(
    conn: sqlite3.Connection, paid: tuple[Payment, ...] | None
) -> None:
    hold(conn, add(conn))
    _, calls = run(conn, quote(paid), EUR_SGD)
    assert calls == ["HERON.SI"]


def test_none_for_what_is_not_held(conn: sqlite3.Connection) -> None:
    new_id = add(conn)  # watched, never bought
    _, calls = run(conn, quote(EUR), EUR_SGD)
    assert calls == ["HERON.SI"]
    hold(conn, new_id, sold=True)
    _, calls = run(conn, quote(EUR), EUR_SGD)
    assert calls == ["HERON.SI"]
    assert stored(conn, new_id) is None


def test_none_for_an_expired_option(conn: sqlite3.Connection) -> None:
    new_id = add(conn)
    hold(conn, new_id)
    instruments.set_expired(conn, new_id, TODAY)
    conn.commit()
    _, calls = run(conn, quote(EUR), EUR_SGD)
    assert calls == []


class TimingOut(FakeFeed):
    """Gives no answer for the symbols in ``silent``."""

    def __init__(self, silent: set[str], *found: Quote) -> None:
        super().__init__({q.symbol: q for q in found})
        self.silent = silent

    def quote(self, symbol: str) -> Quote:
        if symbol in self.silent:
            self.calls.append(symbol)
            raise FeedUnavailable("timed out")
        return super().quote(symbol)


def paid_in(*currencies: str) -> tuple[Payment, ...]:
    return tuple(Payment(NOVEMBER, D("0.1"), c) for c in currencies)


IBIS = Quote("IBIS.SI", "Ibis Yard", "SGD", D(4), TODAY)


@pytest.mark.parametrize("kind", BOTH)
def test_rates_that_time_out_leave_no_holding_unpriced(
    conn: sqlite3.Connection, kind: Kind
) -> None:
    first, second = add(conn), add(conn, "IBIS.SI")
    hold(conn, first)
    hold(conn, second)
    silent = {"EURSGD=X", "GBPSGD=X", "USDSGD=X"}
    feed = TimingOut(silent, quote(paid_in("EUR", "GBP", "USD")), IBIS)
    result = refresh_prices(conn, feed, TODAY, kind)
    assert (result.updated, result.failed) == (2, ())
    assert prices.latest_feed_price(conn, second) == (D(4), TODAY)
    assert result.rates_failed == ("EUR-SGD", "GBP-SGD", "USD-SGD")
    assert not result.unavailable
    assert feed.calls == ["HERON.SI", "IBIS.SI", "EURSGD=X", "GBPSGD=X", "USDSGD=X"]


def test_dividend_rates_stop_after_three_unanswered(
    conn: sqlite3.Connection,
) -> None:
    hold(conn, add(conn))
    silent = {"AUDSGD=X", "EURSGD=X", "GBPSGD=X", "USDSGD=X"}
    feed = TimingOut(silent, quote(paid_in("AUD", "EUR", "GBP", "USD")))
    result = refresh_prices(conn, feed, TODAY, "daily")
    assert feed.calls == ["HERON.SI", "AUDSGD=X", "EURSGD=X", "GBPSGD=X"]
    assert result.rates_failed == ("AUD-SGD", "EUR-SGD", "GBP-SGD", "USD-SGD")


def test_none_is_asked_of_a_feed_the_prices_gave_up_on(
    conn: sqlite3.Connection,
) -> None:
    for ticker in ("HERON.SI", "IBIS.SI", "KITE.SI", "LARK.SI"):
        hold(conn, add(conn, ticker))
    silent = {"IBIS.SI", "KITE.SI", "LARK.SI"}
    feed = TimingOut(silent, quote(EUR), EUR_SGD)
    result = refresh_prices(conn, feed, TODAY, "daily")
    assert "EURSGD=X" not in feed.calls
    assert result.rates_failed == ("EUR-SGD",)


def test_the_time_limit_covers_the_dividend_rates(
    conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    new_id = add(conn)
    hold(conn, new_id)
    feed = FakeFeed({"HERON.SI": quote(EUR), "EURSGD=X": EUR_SGD})
    monkeypatch.setattr(
        refresh, "_seconds", lambda: float(refresh.RUN_LIMIT_S * len(feed.calls))
    )
    result = refresh_prices(conn, feed, TODAY, "daily")
    assert feed.calls == ["HERON.SI"]
    assert (result.updated, result.rates_failed) == (1, ("EUR-SGD",))
    assert stored(conn, new_id) is None


def test_none_for_a_quote_in_a_currency_not_accepted(
    conn: sqlite3.Connection,
) -> None:
    hold(conn, add(conn))
    _, calls = run(conn, quote(EUR, "USD"), EUR_SGD)
    assert calls == ["HERON.SI"]
