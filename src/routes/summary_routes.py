"""The summary page: totals in the base currency, by market."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal

from flask import Blueprint, render_template, url_for
from flask.typing import ResponseReturnValue

from domain.bars import Bar, layout
from domain.conversion import BASE_CURRENCY, rate_book
from domain.earned import in_base
from domain.history import glance
from domain.holdings import OLD_AFTER, load_market, rate_to_base, rates_to_base
from domain.net_worth import Bucket as NetBucket
from domain.net_worth import NetWorth, is_stale, net_worth
from domain.summary import Bucket, bucket_for_market, totals
from importer.service import database_is_empty
from repository import cash_entries, markets, other_assets, snapshots
from repository.markets import Market
from repository.other_assets import KINDS
from routes.portfolio import Rate, refresh_panel, today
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


def _ratio(part: Decimal, whole: Decimal) -> Decimal | None:
    return part / whole if whole else None


@dataclass(frozen=True)
class Line:
    """A row of "Everything together"; a total has no page of its own."""

    label: str
    amount: Decimal
    href: str | None = None
    part: bool = False  # part of the row above, already counted in it


def _lines(
    worth: NetWorth, *, listed: bool, kinds: set[str], cash: bool, retirement: bool
) -> list[Line]:
    """The block's rows, those of empty sections left out, which hold nothing.
    ``worth`` is in cents throughout, so the block adds up to the cent.

    ``kinds`` are the types of the other holdings there are; with more than one,
    each that has something counted is listed under their line.
    """
    holdings = url_for("holdings.holdings", market_code="SGD")
    others = url_for("other_assets.index", _anchor="unlisted")
    lines = []
    if listed:
        lines.append(Line("Holdings", worth.listed.value, holdings))
    if kinds:
        lines.append(Line("Other holdings", worth.unlisted.value, others))
    if len(kinds) > 1:
        lines += [
            Line(KINDS[kind], bucket.value, part=True) for kind, bucket in worth.kinds
        ]
    if cash:
        lines.append(Line("Cash", worth.cash, url_for("cash.index")))
    if lines:
        lines.append(Line("Total", worth.invested_value))
    if retirement:
        href = url_for("other_assets.index", _anchor="cpf")
        lines.append(Line("CPF and SRS", worth.retirement, href))
        lines.append(Line("Total with CPF and SRS", worth.with_retirement))
    return lines


@dataclass(frozen=True)
class Stale:
    """Figures of one sort not updated lately: how many, and the oldest date."""

    count: int
    since: date


def _stale(dates: Iterable[date], day_now: date) -> Stale | None:
    old = [day for day in dates if is_stale(day, day_now)]
    return Stale(len(old), min(old)) if old else None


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
    listed = markets.list_markets(conn)
    book = rate_book(conn, [market.currency for market in listed])
    at_latest = 0  # dividends and sales with no rate of their day
    for market in listed:
        holdings = load_market(conn, market.code, day_now)
        if not holdings:
            continue
        unpriced += sum(h.unpriced for h in holdings)
        stale_dates += [h.price_date for h in holdings if h.stale and h.price_date]
        old_dates += [
            h.price_date for h in holdings if h.old and not h.stale and h.price_date
        ]
        label = f"{market.label} securities"
        found = rate_to_base(conn, market.currency)
        bucket = None
        priced = any(not h.closed and not h.unpriced for h in holdings)
        bar_cost = Decimal(0)
        if found is not None:
            rate, day = found
            valuations = [h.valuation for h in holdings]
            earned = [event for h in holdings for event in h.events]
            realised, dividends, fell_back = in_base(earned, market.currency, book)
            at_latest += fell_back
            bucket = bucket_for_market(
                label,
                market.code,
                valuations,
                rate,
                realised=realised,
                dividends=dividends,
            )
            if day is not None:
                old = day_now - day > OLD_AFTER
                # Said once for a currency, with the first market's symbol.
                rates.setdefault(market.currency, Rate(market.symbol, rate, day, old))
            bar_cost = bucket.cost
            if not priced:
                unpriced_cost = (
                    h.valuation.position.cost for h in holdings if h.unpriced
                )
                bar_cost += sum(unpriced_cost, Decimal(0)) * rate
        rows.append(Row(market, label, bucket, priced, bar_cost))

    funds = other_assets.funds(conn)
    balances = other_assets.balances(conn)
    has_cash = cash_entries.count(conn) > 0
    symbols = markets.symbols_by_currency(conn)
    fund_rates = rates_to_base(conn, {fund.currency for fund in funds})
    for currency, (rate, day) in fund_rates.items():
        if day is not None:
            symbol = symbols.get(currency, currency)
            old = day_now - day > OLD_AFTER
            rates[currency] = Rate(symbol, rate, day, old)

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
    worth = net_worth(
        NetBucket(total.cost, total.value),
        funds,
        balances,
        cash_entries.balance(conn),
        {currency: rate for currency, (rate, _) in fund_rates.items()},
        day_now,
    )
    # Only cash or what is outside the market makes a picture beyond the bars.
    together = (
        _lines(
            worth,
            listed=bool(rows),
            kinds={fund.kind for fund in funds},
            cash=has_cash,
            retirement=bool(balances),
        )
        if has_cash or funds or balances
        else []
    )
    return render_template(
        "summary.html",
        offer_import=not rows and database_is_empty(conn),
        together=together,
        glance=glance(snapshots.recent(conn), day_now),
        left_out=len(worth.left_out),
        stale_funds=_stale((f.as_of for f in funds), day_now),
        stale_balances=_stale((b.as_of for b in balances), day_now),
        foreign_funds=any(f.currency != BASE_CURRENCY for f in funds),
        rows=rows,
        labels=markets.labels(listed),
        total=total,
        shares=shares,
        rates=list(rates.values()),
        at_latest=at_latest,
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
