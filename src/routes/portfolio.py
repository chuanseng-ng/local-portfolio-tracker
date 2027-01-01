"""Reading priced positions from the database, shared by the pages."""

from __future__ import annotations

import re
import secrets
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal

from flask import current_app

from domain.ledger import Txn, Valuation, compute_position, value
from domain.pricing import adjust_price_for_splits
from repository import feed_state, instruments, markets, prices, transactions
from repository.instruments import Instrument
from setup import clock

BASE_CURRENCY = "SGD"
# The one-time id a form is sent with, so that sending it twice acts once.
SUBMISSION_ID = re.compile(r"[A-Za-z0-9_-]{16,64}")
UNSENDABLE = "This form could not be submitted. Reload the page and try again."
# A feed price older than this is flagged.
OLD_AFTER = timedelta(days=4)
MARKET_LABELS = {"SGD": "SGD", "USD": "USD", "GBP": "UK", "TWD": "TWD"}


@dataclass(frozen=True)
class Holding:
    instrument: Instrument
    valuation: Valuation
    price_date: date | None  # of the feed price, when that is the one used
    old: bool  # that price is more than a few days old
    stale: bool  # the latest fetch of it failed
    unchecked: bool  # has a ticker the feed has never answered for
    traded: bool  # has at least one transaction
    split_adjusted: bool  # the price is from before a split, and divided by it
    converted_from: str | None  # the currency the price in use was quoted in

    @property
    def closed(self) -> bool:
        return not self.valuation.position.units

    @property
    def unpriced(self) -> bool:
        return not self.closed and self.valuation.last_price is None


def today() -> date:
    """Today in the running app's ``PORTFOLIO_TIMEZONE``."""
    return clock.today(current_app.extensions["portfolio_config"])


def trade_total(txn: Txn) -> Decimal | None:
    """The money that changed hands; a split moves none."""
    match txn.type:
        case "Buy":
            return txn.units * txn.price + txn.fees
        case "Sell":
            return txn.units * txn.price - txn.fees
        case "Div":
            return txn.units * txn.price
        case _:
            return None


def plain(number: Decimal) -> str:
    """Plain digits with nothing rounded, fit to be typed back into a field."""
    text = format(number, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def load_holding(
    conn: sqlite3.Connection, instrument: Instrument, today: date
) -> Holding:
    history = transactions.list_for_instrument(conn, instrument.id)
    feed = prices.latest_feed_price(conn, instrument.id)
    manual = instrument.manual_price
    feed_price = feed[0] if feed else None
    adjusted = False
    # Only the price that will be used can be the one to tag.
    if manual is not None:
        manual, adjusted = adjust_price_for_splits(
            manual, instrument.manual_price_date, history
        )
    elif feed:
        feed_price, adjusted = adjust_price_for_splits(feed[0], feed[1], history)
    valuation = value(
        compute_position(history),
        manual,
        feed_price,
        instrument.annual_dividend_per_unit,
    )
    price_date = feed[1] if feed and valuation.price_source == "feed" else None
    # Only what is still held, and has a price from the feed, can be behind.
    shown = price_date if valuation.position.units else None
    old = bool(shown and today - shown > OLD_AFTER)
    # Without a ticker nothing is fetched, so nothing can be stale.
    stale = bool(shown and instrument.ticker and instrument.last_fetch_failed_on)
    unchecked = bool(instrument.ticker and not instrument.ticker_checked)
    quoted = instrument.ticker_currency
    converted = (
        quoted
        if price_date
        and quoted
        and quoted != markets.currency_of(conn, instrument.market_code)
        else None
    )
    return Holding(
        instrument,
        valuation,
        price_date,
        old,
        stale,
        unchecked,
        bool(history),
        adjusted,
        converted,
    )


@dataclass(frozen=True)
class RefreshPanel:
    """What the "Refresh prices" button is drawn with."""

    submission_id: str
    last: datetime | None  # when prices last came in, in the owner's zone


def refresh_panel(conn: sqlite3.Connection) -> RefreshPanel:
    zone = current_app.extensions["portfolio_config"].timezone
    at = feed_state.last_updated(conn)
    return RefreshPanel(secrets.token_urlsafe(16), at and at.astimezone(zone))


def load_market(
    conn: sqlite3.Connection, market_code: str, today: date
) -> list[Holding]:
    """Every instrument of a market that has transactions, by name."""
    listed = instruments.list_by_market(conn, market_code, include_archived=True)
    holdings = (load_holding(conn, instrument, today) for instrument in listed)
    return [holding for holding in holdings if holding.traded]


def rate_to_base(
    conn: sqlite3.Connection, currency: str
) -> tuple[Decimal, date | None] | None:
    """What one unit of ``currency`` is worth in the base currency, if known.

    With it, the day the rate is from; the base currency needs none.
    """
    if currency == BASE_CURRENCY:
        return Decimal(1), None
    return prices.latest_rate(conn, f"{currency}-{BASE_CURRENCY}")
