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
from routes.portfolio import MARKET_LABELS, load_market, rate_to_base
from setup.auth import login_required
from setup.db import get_db
from setup.money import fmt_share

bp = Blueprint("summary", __name__)


@dataclass(frozen=True)
class Row:
    """One market on the summary. ``bucket`` is None without an exchange rate."""

    market: Market
    slot: int  # its chart colour, fixed by the market's place in the list
    label: str
    bucket: Bucket | None


def _ratio(part: Decimal, whole: Decimal) -> Decimal | None:
    return part / whole if whole else None


@bp.get("/")
@login_required
def summary() -> ResponseReturnValue:
    conn = get_db()
    today = date.today()
    rows: list[Row] = []
    rates: dict[str, tuple[str, Decimal]] = {}  # currency -> symbol, rate
    unpriced = 0
    stale_dates: list[date] = []
    for slot, market in enumerate(markets.list_markets(conn), 1):
        holdings = load_market(conn, market.code, today)
        if not holdings:
            continue
        unpriced += sum(h.unpriced for h in holdings)
        stale_dates += [h.price_date for h in holdings if h.stale and h.price_date]
        label = f"{MARKET_LABELS.get(market.code, market.code)} securities"
        rate = rate_to_base(conn, market.currency)
        bucket = None
        if rate is not None:
            valuations = [h.valuation for h in holdings]
            bucket = bucket_for_market(label, market.code, valuations, rate)
            if rate != 1:
                rates[market.currency] = (market.symbol, rate)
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
        chart=chart,
        unrealised_pct=_ratio(total.unrealised, total.cost),
        yield_on_cost=_ratio(total.expected_annual_dividends, total.cost),
        unpriced=unpriced,
        stale_count=len(stale_dates),
        stale_since=min(stale_dates, default=None),
    )
