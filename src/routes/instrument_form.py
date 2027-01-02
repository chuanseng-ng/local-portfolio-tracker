"""Adding and changing an instrument, with the check on its ticker.

The check takes two steps, so that it works without JavaScript: a form with a
new ticker comes back showing what the feed found, and is saved only when sent
again with that ticker confirmed. The feed is asked on every step, so nothing
the browser sends can stand in for its answer.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from domain.conversion import convert, missing_rate, rate_pair
from domain.pricing import adjust_price_for_splits
from domain.refresh import store_dividend
from feed.base import BadQuote, Feed, FeedUnavailable, Quote, UnknownSymbol
from repository import (
    cash_entries,
    feed_state,
    instruments,
    markets,
    prices,
    submissions,
    transactions,
)
from repository.instruments import Instrument
from repository.markets import Market
from routes import stale
from routes.portfolio import MARKET_LABELS
from setup.money import parse_decimal

CATEGORIES = ("Dividend", "Growth", "Cold Storage", "Archive", "Cash")
MAX_LENGTHS = {"name": 200, "sector": 40, "ticker": 20}
# The fields in the order they stand in the form.
FIELDS = (
    "name",
    "market",
    "category",
    "sector",
    "unlisted",
    "ticker",
    "manual_price",
    "annual_dividend_per_unit",
)
_PRICE_DP = 6
NO_PRICE_NO_TICKER = "Enter a price, since this has no ticker."
UNKNOWN_TICKER = (
    "No instrument was found for {}. Check the symbol and its exchange suffix, "
    "such as .SI for Singapore."
)
# A colon the upgrade left as it was: LSE:ABCD, or a pair such as BTC:USD.
COLON_TICKER = (
    "No instrument was found for {}. The price feed takes no colon. Type the symbol "
    "first, then a dot and its exchange's suffix, such as ABCD.L for London or "
    "ABCD.SI for Singapore. A US symbol has no suffix. A crypto or currency pair "
    "takes a hyphen instead, such as BTC-USD."
)


@dataclass(frozen=True)
class Details:
    name: str
    market: Market
    category: str
    sector: str | None
    ticker: str | None
    manual_price: Decimal | None
    annual_dividend_per_unit: Decimal | None
    unlisted: bool = False
    use_own_dividend: bool = False  # over the price feed's
    dividend_per_new_unit: bool = False  # the figure needs no split adjustment


@dataclass(frozen=True)
class Check:
    """What the page says about a ticker before it is saved."""

    ticker: str
    quote: Quote | None  # None when it could not be looked up
    market_code: str
    market_label: str
    currency: str  # the market's
    symbol: str  # of the quote's currency
    market_symbol: str
    converted: Decimal | None = None  # the price in the market's currency
    missing: str | None = None  # the currency there is no rate for, to convert
    rate_is_old: bool = False  # there is one for it, too old to convert with
    unusable: bool = False  # the feed answered, with nothing fit to use
    unaccepted: bool = False  # sent again without "Use it anyway" ticked

    @property
    def differs(self) -> bool:
        return self.quote is not None and self.quote.currency != self.currency


@dataclass
class Refused:
    """Nothing was saved: the form is to be shown again."""

    errors: dict[str, str] = field(default_factory=dict)
    check: Check | None = None


@dataclass(frozen=True)
class Saved:
    instrument_id: int


@dataclass(frozen=True)
class AlreadySaved:
    url: str


def find_market(conn: sqlite3.Connection, code: str) -> Market | None:
    return next((m for m in markets.list_markets(conn) if m.code == code), None)


def _typed_ticker(text: str) -> str:
    return text.strip().upper()


def _check_name(
    conn: sqlite3.Connection,
    name: str,
    market: Market,
    instrument: Instrument | None,
) -> str | None:
    """Why the name cannot be used, if it cannot."""
    if instrument and name == instrument.name:
        return None  # left as it is, however it came to be
    if not name:
        return "Enter a name"
    if len(name) > MAX_LENGTHS["name"]:
        return f"At most {MAX_LENGTHS['name']} characters"
    found = instruments.find_by_name(conn, market.code, name)
    if found and (instrument is None or found.id != instrument.id):
        label = MARKET_LABELS.get(market.code, market.code)
        return f"You already have an instrument called {name} in {label}."
    return None


def _read(
    conn: sqlite3.Connection,
    form: Mapping[str, str],
    instrument: Instrument | None,
) -> tuple[Details | None, dict[str, str]]:
    """The submitted details, or a message for each field that is wrong."""
    errors: dict[str, str] = {}
    # An instrument stays in its market: its amounts are in that currency.
    code = instrument.market_code if instrument else form.get("market", "")
    market = find_market(conn, code)
    name = form.get("name")
    if name is None and instrument:
        name = instrument.name
    name = name or ""
    if not instrument or name != instrument.name:
        name = " ".join(name.split())
    if market is None:
        errors["market"] = "Choose a market"
    elif problem := _check_name(conn, name, market, instrument):
        errors["name"] = problem

    category = form.get("category", "")
    if category not in CATEGORIES:
        errors["category"] = "Choose a category"

    sector = form.get("sector", "").strip()
    if len(sector) > MAX_LENGTHS["sector"]:
        errors["sector"] = f"At most {MAX_LENGTHS['sector']} characters"

    unlisted = form.get("unlisted") == "1"
    # Whatever was sent with the box ticked: without script the field still is.
    ticker = "" if unlisted else _typed_ticker(form.get("ticker", ""))
    if len(ticker) > MAX_LENGTHS["ticker"]:
        errors["ticker"] = f"At most {MAX_LENGTHS['ticker']} characters"
    # Which rules out "." and "..", that a URL would read as a folder.
    elif ticker and not any(c.isalnum() for c in ticker):
        errors["ticker"] = "A ticker needs at least one letter or number"

    # An unlisted one may have no price, as the upgrade leaves some, and stay
    # so; one that has a price cannot be left without.
    needs_price = unlisted and (
        instrument is None
        or not instrument.unlisted
        or instrument.manual_price is not None
    )
    numbers: dict[str, Decimal | None] = {}
    for key, allow_zero in (
        ("manual_price", False),
        ("annual_dividend_per_unit", True),
    ):
        text = form.get(key, "").strip()
        numbers[key] = None
        if text:
            try:
                numbers[key] = parse_decimal(
                    text, max_dp=_PRICE_DP, allow_zero=allow_zero
                )
            except ValueError as error:
                errors[key] = str(error)
        elif needs_price and key == "manual_price":
            errors[key] = NO_PRICE_NO_TICKER
    # There is no figure of the feed's to set aside for an unlisted one.
    use_own = not unlisted and bool(form.get("use_my_dividend"))
    if use_own and not form.get("annual_dividend_per_unit", "").strip():
        errors["annual_dividend_per_unit"] = "Enter your yearly dividend figure."

    if errors or market is None:
        return None, errors
    return Details(
        name,
        market,
        category,
        sector or None,
        ticker or None,
        numbers["manual_price"],
        numbers["annual_dividend_per_unit"],
        unlisted,
        use_own,
        bool(form.get("dividend_per_new_unit")),
    ), errors


def _unchanged(details: Details, instrument: Instrument | None) -> bool:
    """Whether the ticker is the one the instrument already has."""
    return instrument is not None and details.ticker == (
        _typed_ticker(instrument.ticker or "") or None
    )


def _symbol(conn: sqlite3.Connection, currency: str) -> str:
    return next(
        (m.symbol for m in markets.list_markets(conn) if m.currency == currency),
        currency,
    )


def _look_up(
    conn: sqlite3.Connection,
    form: Mapping[str, str],
    details: Details,
    feed: Feed | None,
    today: date,
) -> Quote | Refused | None:
    """The quote to save with, None to save unchecked, or why to save nothing."""
    ticker = details.ticker
    assert ticker  # noqa: S101 - only one that is there is looked up
    quote: Quote | None = None
    unusable = False
    try:
        quote = feed.quote(ticker) if feed else None
    except UnknownSymbol:
        message = COLON_TICKER if ":" in ticker else UNKNOWN_TICKER
        return Refused({"ticker": message.format(ticker)})
    except BadQuote:
        unusable = True
    except FeedUnavailable:
        pass

    market = details.market
    check = Check(
        ticker,
        quote,
        market.code,
        MARKET_LABELS.get(market.code, market.code),
        market.currency,
        _symbol(conn, quote.currency) if quote else "",
        market.symbol,
        unusable=unusable,
    )
    if quote and quote.currency != market.currency:
        money = (quote.currency, market.currency)
        missing = missing_rate(conn, *money, today)
        check = replace(
            check,
            converted=convert(conn, quote.price, *money, today),
            missing=missing,
            rate_is_old=bool(
                missing and prices.latest_rate(conn, rate_pair(missing)) is not None
            ),
        )
    if quote is None:
        if _typed_ticker(form.get("unchecked_ticker", "")) == ticker:
            return None
    # What is confirmed is what the panel showed: if the currency or the market
    # is another by now, it is shown again.
    elif (
        _typed_ticker(form.get("confirmed_ticker", "")) == ticker
        and form.get("shown_currency") == quote.currency
        and form.get("shown_market") == market.code
    ):
        if not check.differs or form.get("use_anyway"):
            return quote
        return Refused(check=replace(check, unaccepted=True))
    return Refused(check=check)


def _write(
    conn: sqlite3.Connection,
    details: Details,
    instrument: Instrument | None,
    today: date,
) -> tuple[int, str | None]:
    """Save, and say which instrument and which ticker, as it is now stored."""
    ticker = details.ticker
    if instrument and _unchanged(details, instrument):
        ticker = instrument.ticker  # kept as it was written
    if instrument:
        instrument_id = instrument.id
        instruments.rename(conn, instrument_id, details.name)
        cash_entries.rename_asset(conn, instrument_id, details.name)
    else:
        instrument_id = instruments.create(
            conn,
            name=details.name,
            market_code=details.market.code,
            category=details.category,
        )
    instruments.update_details(
        conn,
        instrument_id,
        category=details.category,
        sector=details.sector,
        ticker=ticker,
        manual_price=details.manual_price,
        annual_dividend_per_unit=_dividend_to_save(conn, details, instrument_id),
        today=today,
        unlisted=details.unlisted,
        use_own_dividend=details.use_own_dividend or details.dividend_per_new_unit,
    )
    return instrument_id, ticker


def _dividend_to_save(
    conn: sqlite3.Connection, details: Details, instrument_id: int
) -> Decimal | None:
    """The yearly dividend to store.

    The box on the form holds the figure as it was typed. Choosing it over the
    feed's dates it today, and a figure dated today is not split-adjusted; so
    one left as it was is stored as what it counts for now, to the places that
    can be typed. One the owner changed, or says is already per new unit, is
    stored as it stands.
    """
    typed = details.annual_dividend_per_unit
    if not details.use_own_dividend or details.dividend_per_new_unit or typed is None:
        return typed
    old = instruments.get(conn, instrument_id)
    if old is None or typed != old.annual_dividend_per_unit:
        return typed
    history = transactions.list_for_instrument(conn, instrument_id)
    adjusted, changed = adjust_price_for_splits(typed, old.dividend_date, history)
    if not changed:
        return typed
    return adjusted.quantize(Decimal(1).scaleb(-_PRICE_DP), rounding=ROUND_HALF_UP)


def _record_quote(
    conn: sqlite3.Connection,
    instrument_id: int,
    ticker: str,
    details: Details,
    quote: Quote,
    today: date,
) -> None:
    """Keep what the owner has just confirmed: the currency, and the price and
    dividends in the market's, if there is a rate to convert them with."""
    feed_state.mark_fetched(conn, instrument_id, ticker, quote.currency)
    store_dividend(conn, instrument_id, ticker, quote, details.market.currency, today)
    price: Decimal | None = quote.price
    if quote.currency != details.market.currency:
        price = convert(
            conn, quote.price, quote.currency, details.market.currency, today
        )
    # Dated as the feed dates it, so that the next close replaces it. A
    # later-dated one, from before there was a ticker, would hide this.
    prices.delete_feed_prices_after(conn, instrument_id, quote.date)
    if price is not None:
        prices.set_feed_price(conn, instrument_id, quote.date, price)


def submit(
    conn: sqlite3.Connection,
    form: Mapping[str, str],
    instrument: Instrument | None,  # None to add one
    feed: Feed | None,
    today: date,
    sent: str,  # the form's one-time id
    saved_url: str,  # where a repeat of this form is sent; "{}" is the new id
) -> Saved | AlreadySaved | Refused:
    """Check a submitted form and, when it is complete, save and commit it."""
    if url := submissions.result_of(conn, sent):
        return AlreadySaved(url)
    details, errors = _read(conn, form, instrument)
    if details is None:
        return Refused(errors)

    quote: Quote | None = None
    # One never checked is looked up again, though its text is the same; not so
    # an expired one, which the feed may well have dropped.
    checked = _unchanged(details, instrument) and bool(
        instrument and (instrument.ticker_checked or instrument.expired_on)
    )
    if details.ticker and not checked:
        # Before the write lock is taken: the feed may be slow to answer.
        found = _look_up(conn, form, details, feed, today)
        if isinstance(found, Refused):
            return found
        quote = found

    conn.execute("BEGIN IMMEDIATE")
    # Both may have changed while the feed was being asked.
    if url := submissions.result_of(conn, sent):
        conn.rollback()
        return AlreadySaved(url)
    stale.check(conn)
    if problem := _check_name(conn, details.name, details.market, instrument):
        conn.rollback()
        return Refused({"name": problem})
    instrument_id, ticker = _write(conn, details, instrument, today)
    if quote and ticker:
        _record_quote(conn, instrument_id, ticker, details, quote, today)
    submissions.record(conn, sent, saved_url.format(instrument_id))
    conn.commit()
    return Saved(instrument_id)
