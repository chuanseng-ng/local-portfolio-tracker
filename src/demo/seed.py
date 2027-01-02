"""An invented portfolio, the same every time, for PORTFOLIO_DEMO.

Every name, ticker, price and rate here is made up.
"""

from __future__ import annotations

import random
import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Literal
from zoneinfo import ZoneInfo

from demo import extras
from domain.ledger import Txn, compute_position
from feed.base import Quote, fx_symbol
from repository import feed_state, imports, instruments, prices, transactions
from setup import clock
from setup.config import DEFAULT_TIMEZONE

# Months are counted from January of this year; the history covers 60 of them.
_FIRST_YEAR = 2022
_LAST_MONTH = 59
_FX_RATE = Decimal("1.30")
_CENT = Decimal("0.01")
# The exchange rates the demo's holdings need.
_PAIRS = ("USD-SGD", "GBP-SGD")
_STALE_DAYS = 10


@dataclass(frozen=True)
class _Holding:
    name: str
    market: str
    category: str
    sector: str | None
    ticker: str | None
    start_price: str  # around the first month
    end_price: str  # the latest price
    buy_months: tuple[int, ...]
    lot: int  # units in each purchase
    annual_dividend: str | None = None  # per unit
    payouts_per_year: int = 0
    sells: tuple[tuple[int, str], ...] = ()  # (month, share of the units held)
    split: tuple[int, int] | None = None  # (month, ratio)
    price_kind: Literal["feed", "manual", "none", "stale"] = "feed"
    fractional: bool = False


_HOLDINGS = (
    _Holding(
        "Harbourfront REIT", "SGD", "Dividend", "Real Estate", "HBFR.DEMO",
        "0.92", "0.81", (1, 8, 15, 27, 39, 51), 1000, "0.056", 2,
    ),
    _Holding(
        "Orchid Bank", "SGD", "Dividend", "Financials", "ORCB.DEMO",
        "28.40", "41.20", (0, 10, 22, 34, 46), 100, "1.44", 2,
        sells=((50, "0.2"),),
    ),
    _Holding(
        "Kestrel Engineering", "SGD", "Growth", "Industrials", "KSTL.DEMO",
        "3.10", "4.65", (3, 14, 30), 800, "0.12", 1,
    ),
    _Holding(
        "Lantern Utilities", "SGD", "Dividend", "Utilities", "LNTU.DEMO",
        "1.85", "1.72", (5, 20, 36), 1500, "0.09", 1, price_kind="stale",
    ),
    _Holding(
        "Tembusu Logistics", "SGD", "Archive", "Industrials", "TMBL.DEMO",
        "1.20", "1.90", (2, 12), 1000, "0.05", 1, sells=((40, "1"),),
    ),
    _Holding(
        "Old Quay Holdings", "SGD", "Archive", None, None,
        "0.45", "0.30", (4,), 2000, price_kind="none",
    ),
    _Holding(
        "Northwind Tech", "USD", "Growth", "Technology", "NWTK.DEMO",
        "420", "152", (2, 9, 18, 26, 40, 52), 4,
        split=(31, 4),
    ),
    _Holding(
        "Cobalt Cloud", "USD", "Growth", "Technology", "CBLT.DEMO",
        "85", "62", (6, 13, 25, 37, 49), 15, sells=((44, "0.25"),),
    ),
    _Holding(
        "Juniper Consumer Staples", "USD", "Dividend", "Consumer Staples",
        "JNPR.DEMO", "54", "66", (0, 16, 32), 25, "1.80", 2,
    ),
    _Holding(
        "Bluepeak Biotech", "USD", "Archive", "Health Care", "BPBT.DEMO",
        "48", "22", (7, 11), 30, sells=((29, "1"),),
    ),
    _Holding(
        "Summit Payments", "USD", "Growth", "Financials", "SMPY.DEMO",
        "190", "265", (15, 28, 45), 6, sells=((55, "0.25"),),
    ),
    _Holding(
        "Pinehollow Energy", "USD", "Dividend", "Energy", "PNHW.DEMO",
        "38", "44", (8, 33), 40, "1.60", 1,
    ),
    _Holding(
        "Albion World Index Fund", "GBP", "Growth", "Diversified", "ALBW.DEMO",
        "82", "118", (1, 7, 13, 19, 25, 31, 37, 43, 49, 55), 8,
        sells=((53, "0.1"),), fractional=True,
    ),
    _Holding(
        "Thames Global Bond Fund", "GBP", "Cold Storage", "Bonds", "THGB.DEMO",
        "5.20", "4.75", (4, 23, 47), 300, "0.18", 1,
    ),
    _Holding(
        "Wessex Dividend Aristocrats Fund", "GBP", "Dividend", "Diversified",
        "WSDA.DEMO", "24", "29", (9, 29), 120, "0.96", 1,
    ),
    _Holding(
        "Meridian Private Income Fund", "GBP", "Dividend", "Private Credit", None,
        "10.00", "10.82", (11, 35), 500, "0.55", 1, price_kind="manual",
    ),
)  # fmt: skip


def _day(month: int, rng: random.Random) -> date:
    return date(_FIRST_YEAR + month // 12, month % 12 + 1, rng.randint(1, 28))


def _price_in(holding: _Holding, month: int, rng: random.Random) -> Decimal:
    """A price on the way from start to end, give or take 6%."""
    start, end = Decimal(holding.start_price), Decimal(holding.end_price)
    # The end price is quoted after any split, the start price before it.
    ratio = holding.split[1] if holding.split else 1
    price = start + (end * ratio - start) * month / _LAST_MONTH
    price *= 1 + Decimal(rng.randint(-60, 60)) / 1000
    if holding.split and month >= holding.split[0]:
        price /= ratio
    return price.quantize(Decimal("0.001"))


def _fee(holding: _Holding, rng: random.Random) -> Decimal:
    low, high = (1000, 2500) if holding.market == "SGD" else (100, 900)
    return rng.randint(low, high) * _CENT


def _later_dividends(holding: _Holding, history: list[Txn], today: date) -> list[Txn]:
    """The payouts after the planned months, up to ``today``, so that there are
    recent ones however late the demo is started. They are on fixed days."""
    held = compute_position(history).units
    if not held or not holding.payouts_per_year:
        return []
    assert holding.annual_dividend  # noqa: S101
    step = 12 // holding.payouts_per_year
    month = holding.buy_months[0] + 3
    month += step * len(range(month, _LAST_MONTH + 1, step))
    per_payout = Decimal(holding.annual_dividend) / holding.payouts_per_year
    price = per_payout.quantize(Decimal("0.0001"))
    found = []
    while (day := date(_FIRST_YEAR + month // 12, month % 12 + 1, 15)) <= today:
        found.append(Txn(None, day, "Div", held, price, Decimal(0), None))
        month += step
    return found


def _history(holding: _Holding, rng: random.Random) -> list[Txn]:
    """One holding's planned transactions, oldest first."""
    events: list[tuple[int, Literal["Buy", "Sell", "Div", "Split"], str]] = [
        (month, "Buy", "") for month in holding.buy_months
    ]
    events += [(month, "Sell", share) for month, share in holding.sells]
    if holding.split:
        events.append((holding.split[0], "Split", ""))
    if holding.payouts_per_year:
        step = 12 // holding.payouts_per_year
        sold_out = [month for month, share in holding.sells if share == "1"]
        end = sold_out[0] if sold_out else _LAST_MONTH + 1
        first = holding.buy_months[0] + 3
        events += [(month, "Div", "") for month in range(first, end, step)]

    history: list[Txn] = []
    zero = Decimal(0)
    for month, kind, share in sorted(events, key=lambda event: event[0]):
        day = _day(month, rng)
        # Days are random, so keep the order the events were planned in.
        if history:
            day = max(day, history[-1].date)
        held = compute_position(history).units
        units, price, fees, ratio = zero, zero, zero, None
        split = holding.split
        if kind == "Buy":
            lot = holding.lot * (split[1] if split and month >= split[0] else 1)
            units = Decimal(lot)
            if holding.fractional:
                units += Decimal(rng.randint(1, 9999)) / 10000
            price, fees = _price_in(holding, month, rng), _fee(holding, rng)
        elif kind == "Sell":
            units = held if share == "1" else (held * Decimal(share)).quantize(1)
            price, fees = _price_in(holding, month, rng), _fee(holding, rng)
        elif kind == "Div":
            assert holding.annual_dividend  # noqa: S101
            units = held
            per_payout = Decimal(holding.annual_dividend) / holding.payouts_per_year
            price = per_payout.quantize(Decimal("0.0001"))
        elif split:
            ratio = Decimal(split[1])
        history.append(Txn(None, day, kind, units, price, fees, ratio))
    return history


def _add(
    conn: sqlite3.Connection, holding: _Holding, today: date, rng: random.Random
) -> None:
    instrument_id = instruments.create(
        conn,
        name=holding.name,
        market_code=holding.market,
        category=holding.category,
        sector=holding.sector,
        ticker=holding.ticker,
    )
    instruments.update_details(
        conn,
        instrument_id,
        category=holding.category,
        sector=holding.sector,
        ticker=holding.ticker,
        manual_price=(
            Decimal(holding.end_price) if holding.price_kind == "manual" else None
        ),
        annual_dividend_per_unit=(
            Decimal(holding.annual_dividend) if holding.annual_dividend else None
        ),
        today=today,
    )
    if holding.ticker:  # the demo's feed knows each of them
        # The London funds are priced in US dollars.
        currency = {"SGD": "SGD", "TWD": "TWD"}.get(holding.market, "USD")
        feed_state.mark_fetched(conn, instrument_id, holding.ticker, currency)
    history = _history(holding, rng)
    for txn in history + _later_dividends(holding, history, today):
        transactions.insert(conn, instrument_id, txn, None)
    if holding.price_kind in ("feed", "stale"):
        age = _STALE_DAYS if holding.price_kind == "stale" else rng.randint(0, 2)
        prices.set_price(
            conn,
            instrument_id,
            today - timedelta(days=age),
            Decimal(holding.end_price),
            "feed",
        )


def demo_quotes(today: date) -> dict[str, Quote]:
    """What the demo's stand-in feed answers: the prices the seed ends on."""
    quotes = {
        holding.ticker: Quote(
            holding.ticker,
            holding.name,
            "SGD" if holding.market == "SGD" else "USD",
            Decimal(holding.end_price),
            today,
        )
        for holding in _HOLDINGS
        if holding.ticker
    }
    symbol = fx_symbol("USD-SGD")
    quotes[symbol] = Quote(symbol, "USD/SGD", "SGD", _FX_RATE, today)
    return quotes


def demo_closes(today: date) -> dict[str, dict[date, Decimal]]:
    """The past rates the stand-in feed answers with: those the seed stores."""
    return {fx_symbol(pair): extras.past_rates(pair, today) for pair in _PAIRS}


def seed(conn: sqlite3.Connection, today: date | None = None) -> None:
    """Fill an empty database and commit; do nothing if anything of an owner's
    is there: an instrument, a transaction, cash, another holding, a balance or
    a row of history.

    Feed prices, recent dividends and the history are dated relative to
    ``today`` (default: the current date in the default ``PORTFOLIO_TIMEZONE``).
    """
    today = today or clock.today_in(ZoneInfo(DEFAULT_TIMEZONE))
    rng = random.Random(7)  # noqa: S311 - invented data, not a secret
    with conn:  # all or nothing
        # The write lock comes before the check, so that two processes starting
        # together cannot both fill it.
        conn.execute("BEGIN IMMEDIATE")
        if (
            imports.holds_data(conn)
            or conn.execute(
                "SELECT 1 FROM snapshots UNION ALL SELECT 1 FROM snapshot_skips"
            ).fetchone()
        ):
            return
        for holding in _HOLDINGS:
            _add(conn, holding, today, rng)
        for pair in _PAIRS:
            prices.set_rate(conn, pair, today, _FX_RATE)
            for day, rate in extras.past_rates(pair, today).items():
                prices.set_rate(conn, pair, day, rate)
        extras.add(conn, today)
