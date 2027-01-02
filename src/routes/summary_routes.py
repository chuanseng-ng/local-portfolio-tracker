"""The summary page: totals in the base currency, by market."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal

from flask import Blueprint, render_template
from flask.typing import ResponseReturnValue

from domain.bars import Bar, layout
from domain.holdings import OLD_AFTER, load_market, rate_to_base
from domain.summary import Bucket, bucket_for_market, totals
from importer.service import database_is_empty
from repository import cash_entries, markets, snapshots
from repository.markets import Market
from routes.portfolio import MARKET_LABELS, refresh_panel, today
from setup.auth import login_required
from setup.db import get_db

bp = Blueprint("summary", __name__)


@dataclass(frozen=True)
class Row:
    """One market on the summary. ``bucket`` is None without an exchange rate."""

    market: Market
    label: str
    bucket: Bucket | None
    priced: bool = False  # something still held has a price
    # What the bar calls cost: that of the priced holdings, or, where nothing held
    # has a price, what those holdings cost. The totals leave the latter out.
    bar_cost: Decimal = Decimal(0)
    bar: Bar | None = None  # cost against value, on the page's shared scale

    @property
    def unpriced_only(self) -> bool:
        return bool(self.bucket and self.bucket.unpriced_count and not self.priced)


@dataclass(frozen=True)
class Rate:
    """An exchange rate used on the page."""

    symbol: str
    rate: Decimal
    day: date
    old: bool  # old enough to warn about, as prices are


def _ratio(part: Decimal, whole: Decimal) -> Decimal | None:
    return part / whole if whole else None


@bp.get("/")
@login_required
def summary() -> ResponseReturnValue:
    conn = get_db()
    day_now = today()
    rows: list[Row] = []
    rates: dict[str, Rate] = {}  # by currency
    unpriced = 0
    stale_dates: list[date] = []  # of prices whose latest fetch failed
    old_dates: list[date] = []  # of the others that are some days old
    for market in markets.list_markets(conn):
        holdings = load_market(conn, market.code, day_now)
        if not holdings:
            continue
        unpriced += sum(h.unpriced for h in holdings)
        stale_dates += [h.price_date for h in holdings if h.stale and h.price_date]
        old_dates += [
            h.price_date for h in holdings if h.old and not h.stale and h.price_date
        ]
        label = f"{MARKET_LABELS.get(market.code, market.code)} securities"
        found = rate_to_base(conn, market.currency)
        bucket = None
        priced = any(not h.closed and not h.unpriced for h in holdings)
        bar_cost = Decimal(0)
        if found is not None:
            rate, day = found
            valuations = [h.valuation for h in holdings]
            bucket = bucket_for_market(label, market.code, valuations, rate)
            if day is not None:
                old = day_now - day > OLD_AFTER
                rates[market.currency] = Rate(market.symbol, rate, day, old)
            bar_cost = bucket.cost
            if not priced:
                unpriced_cost = (
                    h.valuation.position.cost for h in holdings if h.unpriced
                )
                bar_cost += sum(unpriced_cost, Decimal(0)) * rate
        rows.append(Row(market, label, bucket, priced, bar_cost))

    buckets = [row.bucket for row in rows if row.bucket]
    bars = iter(
        layout(
            [
                (row.bar_cost, None if row.unpriced_only else row.bucket.value)
                for row in rows
                if row.bucket
            ]
        )
    )
    rows = [replace(row, bar=next(bars)) if row.bucket else row for row in rows]
    total = totals(buckets)
    shares = {
        row.market.code: _ratio(row.bucket.value, total.value)
        for row in rows
        if row.bucket
    }
    return render_template(
        "summary.html",
        offer_import=not rows and database_is_empty(conn),
        # None where there are no entries, and so nothing to say.
        cash=cash_entries.balance(conn) if cash_entries.count(conn) else None,
        rows=rows,
        labels=MARKET_LABELS,
        total=total,
        shares=shares,
        rates=list(rates.values()),
        unrealised_pct=_ratio(total.unrealised, total.cost),
        yield_on_cost=_ratio(total.expected_annual_dividends, total.cost),
        unpriced=unpriced,
        stale_count=len(stale_dates),
        stale_since=min(stale_dates, default=None),
        old_count=len(old_dates),
        old_since=min(old_dates, default=None),
        refresh=refresh_panel(conn),
        skipped=snapshots.latest_skip(conn),
        today=day_now,
        anything_priced=any(row.priced for row in rows if row.bucket),
    )
