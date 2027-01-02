"""What may be done with a market, and what a new one is made of."""

from __future__ import annotations

import datetime as dt
import re
import sqlite3

from domain.conversion import BASE_CURRENCY
from domain.currencies import CODES, usual_symbol
from domain.holdings import load_market
from repository import markets, other_assets
from repository.markets import Market

# The market of the base currency, which everything else is counted in.
BASE_MARKET = "SGD"
MAX_NAME = 12
MAX_SYMBOL = 4
# A symbol is taken off a typed amount, so it may hold no digit, comma or sign,
# and neither begin nor end with the point of one such as ".5".
_NUMBERISH = re.compile(r"[\d,+\-\u2212]|^\.|\.$")
# The furthest along the order that a restored market may claim to be.
MAX_SORT_ORDER = 1_000_000
NO_NAME = "Enter a name."
LONG_NAME = f"At most {MAX_NAME} characters."
NAME_TAKEN = "There is already a market called {}."
NO_CURRENCY = "Enter a three-letter currency code, such as HKD."
UNKNOWN_CURRENCY = "{} is not a currency code. Check the spelling, such as HKD or JPY."
LONG_SYMBOL = f"At most {MAX_SYMBOL} characters."
BAD_SYMBOL = (
    "Use a symbol without digits, commas, + or −, hidden characters, or a point "
    "at either end."
)
BAD_NAME = "Use a name without hidden characters."
FIXED_CURRENCY = (
    "The currency cannot be changed once something is recorded in this market."
)
BASE_FIXED = "{} is what everything is counted in, so its currency cannot be changed."
BASE_STAYS = "{} is what everything is counted in, so it cannot be {}."
STILL_HELD = (
    "You still hold something in {}, so it cannot be hidden. Record the sale first."
)
HOLDS_RECORDS = "{} cannot be removed: {} recorded in it. Hide it instead."
HOLDS_CURRENCY = (
    "{} cannot be {}: other holdings are kept in {}, and no other market has "
    "that currency."
)


def check(
    conn: sqlite3.Connection,
    name: str,
    currency: str,
    symbol: str,
    editing: Market | None = None,
) -> tuple[tuple[str, str, str], dict[str, str]]:
    """The name, currency and symbol to store, and a message for each field that
    is wrong. ``currency`` is empty where the form did not offer it."""
    errors: dict[str, str] = {}
    name = " ".join(name.split())
    currency = currency.strip().upper()
    symbol = symbol.strip()
    if not name:
        errors["name"] = NO_NAME
    elif len(name) > MAX_NAME:
        errors["name"] = LONG_NAME
    elif not name.isprintable():
        errors["name"] = BAD_NAME
    elif markets.label_taken(conn, name, editing.code if editing else ""):
        errors["name"] = NAME_TAKEN.format(name)

    if editing and (not currency or currency == editing.currency):
        currency = editing.currency
    elif not re.fullmatch(r"[A-Z]{3}", currency):
        errors["currency"] = NO_CURRENCY
    elif currency not in CODES:
        errors["currency"] = UNKNOWN_CURRENCY.format(currency)
    elif editing and (refused := why_currency_fixed(conn, editing)):
        errors["currency"] = refused

    # The usual symbol of the old currency, left as it was, goes with it.
    if (
        editing
        and currency != editing.currency
        and symbol == editing.symbol == usual_symbol(editing.currency)
    ):
        symbol = ""

    if len(symbol) > MAX_SYMBOL:
        errors["symbol"] = LONG_SYMBOL
    elif _NUMBERISH.search(symbol) or not symbol.isprintable():
        errors["symbol"] = BAD_SYMBOL
    elif not symbol:
        symbol = usual_symbol(currency)
    return (name, currency, symbol), errors


# A code is part of a page's address.
_CODE = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,15}")


def unlike_the_apps(market: Market) -> str | None:
    """Why the app could not have stored this market, if it could not."""
    if not _CODE.fullmatch(market.code):
        return "its code"
    if market.currency not in CODES:
        return "its currency"
    name, symbol = market.label, market.symbol
    if not 0 < len(name) <= MAX_NAME or name != name.strip() or not name.isprintable():
        return "its name"
    if (
        not 0 < len(symbol) <= MAX_SYMBOL
        or _NUMBERISH.search(symbol)
        or not symbol.isprintable()
    ):
        return "its symbol"
    if market.code == BASE_MARKET and (
        market.currency != BASE_CURRENCY or market.hidden
    ):
        return f"{BASE_MARKET} is in {BASE_CURRENCY} and is not hidden"
    return None


def _strands_funds(conn: sqlite3.Connection, market: Market) -> bool:
    """Whether other holdings are in a currency only this market has."""
    alone = not any(
        other.currency == market.currency and other.code != market.code
        for other in markets.list_markets(conn)
    )
    return alone and any(
        fund.currency == market.currency for fund in other_assets.funds(conn)
    )


def why_currency_fixed(conn: sqlite3.Connection, market: Market) -> str | None:
    if market.code == BASE_MARKET:
        return BASE_FIXED.format(market.label)
    if market.code in markets.recorded(conn):
        return FIXED_CURRENCY
    if _strands_funds(conn, market):
        return HOLDS_CURRENCY.format(market.label, "changed", market.currency)
    return None


def why_not_remove(conn: sqlite3.Connection, market: Market) -> str | None:
    if market.code == BASE_MARKET:
        return BASE_STAYS.format(market.label, "removed")
    if found := markets.recorded(conn).get(market.code):
        count = found.instruments
        what = "1 instrument is" if count == 1 else f"{count:,} instruments are"
        return HOLDS_RECORDS.format(market.label, what)
    # The base currency always has its own market.
    if market.currency != BASE_CURRENCY and _strands_funds(conn, market):
        return HOLDS_CURRENCY.format(market.label, "removed", market.currency)
    return None


def why_not_hide(
    conn: sqlite3.Connection, market: Market, today: dt.date
) -> str | None:
    """A market with something in it stays, so that what it is worth has its
    tab. One that comes to hold something again while hidden is still counted
    and shown on the summary."""
    if market.code == BASE_MARKET:
        return BASE_STAYS.format(market.label, "hidden")
    held = load_market(conn, market.code, today)
    if any(holding.valuation.position.units for holding in held):
        return STILL_HELD.format(market.label)
    return None
