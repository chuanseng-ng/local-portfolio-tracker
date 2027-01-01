"""Reading priced positions from the database, shared by the pages."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from fractions import Fraction

from domain.ledger import Txn, Valuation, compute_position, value
from domain.pricing import adjust_price_for_splits
from repository import instruments, prices, transactions
from repository.instruments import Instrument

BASE_CURRENCY = "SGD"
# A feed price older than this is flagged.
STALE_AFTER = timedelta(days=4)
MARKET_LABELS = {"SGD": "SGD", "USD": "USD", "GBP": "UK", "TWD": "TWD"}


@dataclass(frozen=True)
class Holding:
    instrument: Instrument
    valuation: Valuation
    price_date: date | None  # of the feed price, when that is the one used
    stale: bool
    traded: bool  # has at least one transaction
    split_adjusted: bool  # the price is from before a split, and divided by it

    @property
    def closed(self) -> bool:
        return not self.valuation.position.units

    @property
    def unpriced(self) -> bool:
        return not self.closed and self.valuation.last_price is None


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


def split_terms(ratio: Decimal) -> tuple[str, str]:
    """A stored split ratio as (new units, for every old units).

    A third is stored as 0.333…, so look for the small fraction that gives back
    exactly the same ratio; failing that, it is "ratio for 1".
    """
    fraction = Fraction(ratio).limit_denominator(1_000_000)
    new, old = Decimal(fraction.numerator), Decimal(fraction.denominator)
    if new / old == ratio:
        return plain(new), plain(old)
    return plain(ratio), "1"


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
    stale = bool(
        price_date and valuation.position.units and today - price_date > STALE_AFTER
    )
    return Holding(instrument, valuation, price_date, stale, bool(history), adjusted)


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
