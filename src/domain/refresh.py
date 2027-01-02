"""Bringing prices and exchange rates up to date from the feed.

A failed fetch writes no price and deletes none. Each instrument is committed
on its own, so that no lock is held while the feed is being asked.
"""

from __future__ import annotations

import datetime as dt
import math
import sqlite3
import threading
import time
from dataclasses import dataclass, replace

from domain.conversion import BASE_CURRENCY, convert, rate_pair
from domain.ledger import compute_position
from domain.pricing import last_twelve_months, trailing_dividend
from feed.base import BadQuote, Feed, FeedUnavailable, Quote, UnknownSymbol, fx_symbol
from repository import (
    feed_state,
    instruments,
    markets,
    other_assets,
    prices,
    transactions,
)
from repository.feed_state import Kind
from setup import clock

MANUAL_INTERVAL_S = 60
# This many requests in a row with no answer: stop asking.
_GIVE_UP_AFTER = 3
# Nor is anything more asked once a run has taken this long.
RUN_LIMIT_S = 60

_RUNNING = threading.Lock()


@dataclass(frozen=True)
class RefreshResult:
    updated: int
    failed: tuple[str, ...]  # instrument names, in name order
    rates_updated: int
    rates_failed: tuple[str, ...]  # pairs
    unavailable: bool  # the feed could not be reached at all
    older: int = 0  # answered with less than is already stored


class RefreshRunning(Exception):
    """Another refresh has not finished."""


class RefreshTooSoon(Exception):
    """A manual refresh finished less than a minute ago."""

    def __init__(self, seconds: int) -> None:
        super().__init__(seconds)
        self.seconds = seconds


def is_running() -> bool:
    return _RUNNING.locked()


def seconds_until_next_manual(conn: sqlite3.Connection, now: dt.datetime) -> int:
    """How long before a manual refresh is allowed again; 0 when it is."""
    last = feed_state.last_finished(conn, "manual")
    if last is None:
        return 0
    passed = (now - last).total_seconds()
    # A clock that has been put back must not lock the button.
    if passed < 0:
        return 0
    return max(0, math.ceil(MANUAL_INTERVAL_S - passed))


def _seconds() -> float:
    return time.monotonic()


class _Asker:
    """The feed for one run, which stops asking one that does not answer, and
    any feed once the run has gone on too long."""

    def __init__(self, feed: Feed) -> None:
        self._feed = feed
        self._in_a_row = 0  # requests with no answer
        self._unanswered = False
        self._answered = False
        self._end = _seconds() + RUN_LIMIT_S

    @property
    def unreachable(self) -> bool:
        return self._unanswered and not self._answered

    def quote(self, symbol: str) -> Quote | None:
        """The quote, or None when there is none to be had."""
        if self._in_a_row >= _GIVE_UP_AFTER or _seconds() >= self._end:
            return None
        found = None
        try:
            found = self._feed.quote(symbol)
        # These two are answers, about this symbol alone.
        except (BadQuote, UnknownSymbol):
            pass
        except FeedUnavailable:
            self._in_a_row += 1
            self._unanswered = True
            return None
        self._in_a_row = 0
        self._answered = True
        return found


def refresh_prices(
    conn: sqlite3.Connection, feed: Feed, today: dt.date, kind: Kind
) -> RefreshResult:
    """Fetch every price and rate the portfolio uses, and commit them.

    Raises ``RefreshRunning`` while another run is going, and
    ``RefreshTooSoon`` for a manual run within a minute of the last one.
    """
    if not _RUNNING.acquire(blocking=False):
        raise RefreshRunning
    try:
        if kind == "manual":
            wait = seconds_until_next_manual(conn, clock.utc_now())
            if wait:
                raise RefreshTooSoon(wait)
        return _run(conn, _Asker(feed), today, kind)
    finally:
        _RUNNING.release()


def _run(
    conn: sqlite3.Connection, feed: _Asker, today: dt.date, kind: Kind
) -> RefreshResult:
    listed = instruments.list_for_feed(conn)
    currencies = {m.code: m.currency for m in markets.list_markets(conn)}
    # What a ticker converts between: its quotes' currency and its market's.
    converting = {
        currency
        for instrument in listed
        if instrument.ticker_currency
        and instrument.ticker_currency != currencies[instrument.market_code]
        for currency in (
            instrument.ticker_currency,
            currencies[instrument.market_code],
        )
    }
    in_use = {currencies[code] for code in instruments.markets_in_use(conn)}
    in_use |= {fund.currency for fund in other_assets.funds(conn)}
    # Those prices are converted with, before the ones only totals use.
    pairs = [rate_pair(c) for c in sorted(converting - {BASE_CURRENCY})]
    pairs += [rate_pair(c) for c in sorted(in_use - converting - {BASE_CURRENCY})]
    if not listed and not pairs:
        return RefreshResult(0, (), 0, (), False)
    run_id = feed_state.start_run(conn, kind, clock.utc_now())
    conn.commit()

    updated = older = rates_updated = 0
    failed: list[str] = []
    rates_failed: list[str] = []

    def fetch_rate(pair: str) -> None:
        nonlocal rates_updated
        quote = feed.quote(fx_symbol(pair))
        if quote and quote.currency == BASE_CURRENCY:
            prices.set_rate(conn, pair, quote.date, quote.price)
            conn.commit()
            rates_updated += 1
        else:
            rates_failed.append(pair)

    # Rates only a dividend needs are known once its quote has said so.
    asked = set(pairs)

    def fetch_dividend_rates(
        instrument_id: int, quote: Quote, market_currency: str
    ) -> None:
        others = _dividend_currencies(quote, market_currency, today)
        if not others or not _held(conn, instrument_id):
            return
        needed = {*others, market_currency} - {BASE_CURRENCY}
        for pair in sorted(rate_pair(c) for c in needed):
            if pair not in asked:
                asked.add(pair)
                fetch_rate(pair)

    try:
        # Before the prices: a run cut short must not go without them.
        for pair in pairs:
            fetch_rate(pair)

        for instrument in listed:
            ticker = instrument.ticker
            assert ticker  # noqa: S101 - only those with one are listed
            quote = feed.quote(ticker)
            market = currencies[instrument.market_code]
            price = None
            # Any currency but the accepted one is a failed fetch.
            if quote and quote.currency == (instrument.ticker_currency or market):
                price = (
                    quote.price
                    if quote.currency == market
                    else convert(conn, quote.price, quote.currency, market, today)
                )
            # Before anything is written, so that no lock is held meanwhile.
            if quote and price is not None:
                fetch_dividend_rates(instrument.id, quote, market)
            stored = False
            if quote is None or price is None:
                feed_state.mark_failed(conn, instrument.id, ticker, today)
                failed.append(instrument.name)
            else:
                if _older(conn, instrument.id, quote):
                    # Nothing newer to be had: price, stale flag and all stay.
                    older += 1
                elif feed_state.mark_fetched(
                    conn, instrument.id, ticker, quote.currency
                ):
                    prices.set_feed_price(conn, instrument.id, quote.date, price)
                    stored = True
                store_dividend(conn, instrument.id, ticker, quote, market, today)
            conn.commit()
            updated += stored  # counted once it is committed
    finally:
        # Whatever happened, the run is over. What was being written is not kept.
        conn.rollback()
        feed_state.finish_run(conn, run_id, clock.utc_now(), updated, len(failed))
        conn.commit()
    return RefreshResult(
        updated,
        tuple(sorted(failed, key=str.lower)),
        rates_updated,
        tuple(rates_failed),
        feed.unreachable,
        older,
    )


def store_dividend(
    conn: sqlite3.Connection,
    instrument_id: int,
    ticker: str,
    quote: Quote,
    market_currency: str,
    today: dt.date,
) -> None:
    """Keep the last year's dividends in the market's currency, when the quote
    tells of them and there is a rate to convert each with."""
    if quote.dividends is None:
        if quote.dividends_unit_unknown:
            instruments.set_dividend_unit_unknown(conn, instrument_id, ticker)
        return
    paid = []
    for payment in last_twelve_months(quote.dividends, today):
        currency = payment.currency or quote.currency
        if currency != market_currency:
            amount = convert(conn, payment.amount, currency, market_currency, today)
            if amount is None:
                return
            payment = replace(payment, amount=amount)
        paid.append(payment)
    found = trailing_dividend(paid, today)
    instruments.set_feed_dividend(conn, instrument_id, ticker, found, today)


def _dividend_currencies(
    quote: Quote, market_currency: str, today: dt.date
) -> set[str]:
    """The currencies, other than the market's, the last year's were paid in."""
    paid = last_twelve_months(quote.dividends or (), today)
    return {p.currency or quote.currency for p in paid} - {market_currency}


def _held(conn: sqlite3.Connection, instrument_id: int) -> bool:
    history = transactions.list_for_instrument(conn, instrument_id)
    return bool(compute_position(history).units)


def _older(conn: sqlite3.Connection, instrument_id: int, quote: Quote) -> bool:
    latest = prices.latest_feed_price(conn, instrument_id)
    return latest is not None and quote.date < latest[1]
