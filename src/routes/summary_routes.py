"""The summary page: totals in the base currency, by market."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from flask import Blueprint, render_template
from flask.typing import ResponseReturnValue

from domain.summary import Bucket, bucket_for_market, totals
from repository import markets
from repository.markets import Market
from routes.portfolio import (
    MARKET_LABELS,
    STALE_AFTER,
    load_market,
    rate_to_base,
)
from setup.auth import login_required
from setup.db import get_db
from setup.money import fmt_share, shown_gain

bp = Blueprint("summary", __name__)


@dataclass(frozen=True)
class Row:
    """One market on the summary. ``bucket`` is None without an exchange rate."""

    market: Market
    slot: int  # its chart colour, fixed by the market's place in the list
    label: str
    bucket: Bucket | None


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
    today = date.today()
    rows: list[Row] = []
    rates: dict[str, Rate] = {}  # by currency
    unpriced = 0
    stale_dates: list[date] = []
    for slot, market in enumerate(markets.list_markets(conn), 1):
        holdings = load_market(conn, market.code, today)
        if not holdings:
            continue
        unpriced += sum(h.unpriced for h in holdings)
        stale_dates += [h.price_date for h in holdings if h.stale and h.price_date]
        label = f"{MARKET_LABELS.get(market.code, market.code)} securities"
        found = rate_to_base(conn, market.currency)
        bucket = None
        if found is not None:
            rate, day = found
            valuations = [h.valuation for h in holdings]
            bucket = bucket_for_market(label, market.code, valuations, rate)
            if day is not None:
                old = today - day > STALE_AFTER
                rates[market.currency] = Rate(market.symbol, rate, day, old)
        rows.append(Row(market, slot, label, bucket))

    total = totals([row.bucket for row in rows if row.bucket])
    shares = {
        row.market.code: _ratio(row.bucket.value, total.value)
        for row in rows
        if row.bucket
    }
    chart = [
        {
            "label": row.label,
            "slot": row.slot,
            "value": format(row.bucket.value, "f"),
            "share": fmt_share(shares[row.market.code]),
        }
        for row in rows
        if row.bucket and row.bucket.value > 0
    ]
    return render_template(
        "summary.html",
        rows=rows,
        total=total,
        shares=shares,
        rates=list(rates.values()),
        shown_gains={
            row.market.code: shown_gain(row.bucket.value, row.bucket.cost)
            for row in rows
            if row.bucket
        },
        total_gain=shown_gain(total.value, total.cost),
        chart=chart,
        unrealised_pct=_ratio(total.unrealised, total.cost),
        yield_on_cost=_ratio(total.expected_annual_dividends, total.cost),
        unpriced=unpriced,
        stale_count=len(stale_dates),
        stale_since=min(stale_dates, default=None),
    )
