"""The history page: value, cost, gain and dividends over time. Read only."""

from __future__ import annotations

from flask import Blueprint, current_app, render_template, request
from flask.typing import ResponseReturnValue

from domain import history, rate_history
from domain.conversion import rate_book
from domain.holdings import rates_to_base
from domain.snapshot_scope import unsure_day
from importer.service import database_is_empty
from repository import markets, snapshots, transactions
from routes.portfolio import Rate, today
from setup.auth import login_required
from setup.db import get_db
from setup.money import shown_gain

bp = Blueprint("history", __name__)

PAGE_SIZE = 50
# Each range's key, what its link shows and, where that is short, what it says.
_RANGE_LINKS = (
    ("1m", "1M", "1 month"),
    ("6m", "6M", "6 months"),
    ("1y", "1Y", "1 year"),
    ("all", "All", None),
)


def _page_number() -> int:
    text = request.args.get("page", "")
    if not (text.isascii() and text.isdigit() and len(text) <= 9):
        return 1
    return max(int(text), 1)


@bp.get("/history")
@login_required
def index() -> ResponseReturnValue:
    conn = get_db()
    key = history.range_of(request.args.get("range", ""))
    every = snapshots.days(conn)
    # Rows that counted holdings only are listed, but not drawn or compared.
    found = history.window(history.comparable(every), key)
    rows = found.rows
    listed = [d for d in every if found.start is None or d.date >= found.start]
    skipped = snapshots.skips(conn)
    context: dict[str, object] = {
        "range_key": key,
        "ranges": _RANGE_LINKS,
        "rows": rows,
        "skipped": skipped,
        "skipped_currencies": sorted({c for s in skipped for c in s.currencies}),
    }
    if not rows:
        return render_template(
            "history.html", offer_import=database_is_empty(conn), **context
        )

    first, last = rows[0], rows[-1]
    pages = (len(listed) + PAGE_SIZE - 1) // PAGE_SIZE
    page = min(_page_number(), pages)
    newest_first = listed[::-1][(page - 1) * PAGE_SIZE : page * PAGE_SIZE]
    payments = transactions.dividends(conn)
    # Each day's rate, as the summary converts "dividends collected".
    income = history.income(
        payments,
        rate_book(conn, {p.currency for p in payments}),
        key,
        found.start,
        listed[0].date,
        last.date,
        today(),
    )
    symbols = {m.currency: m.symbol for m in markets.list_markets(conn)}
    stood_in = [
        Rate(symbols[currency], rate, day, False)
        for currency, (rate, day) in rates_to_base(conn, income.fallback).items()
        if day is not None
    ]
    config = current_app.extensions["portfolio_config"]
    unsure = unsure_day(conn, config.timezone, config.daily_job_time)
    return render_template(
        "history.html",
        first=first,
        last=last,
        last_gain_ratio=history.gain_ratio(last),
        value_change=shown_gain(last.value, first.value),
        gain_change=history.gain(last) - history.gain(first),
        # Said only where the range asked for reaches back before the rows.
        history_begins=(
            every[0].date if found.start and found.start < every[0].date else None
        ),
        # A day left off the chart still has a row.
        missing=(last.date - first.date).days
        + 1
        - sum(first.date <= d.date <= last.date for d in listed),
        holdings_only=[d.date for d in listed if not d.whole],
        listed=len(listed),
        # Later than ``last`` where the latest rows counted holdings only.
        table_end=listed[-1].date,
        unsure=unsure if any(d.date == unsure for d in listed) else None,
        chart=history.chart(history.sample(rows)),
        income=income,
        stood_in=stood_in,
        looks=None
        if current_app.extensions["feed"] is None
        else rate_history.looking(conn, today(), income.fallback),
        left_out_symbols=[symbols[currency] for currency in income.left_out],
        table=[(r, history.gain(r), history.gain_ratio(r)) for r in newest_first],
        page=page,
        pages=pages,
        **context,
    )
