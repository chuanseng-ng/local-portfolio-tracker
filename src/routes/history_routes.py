"""The history page: value, cost, gain and dividends over time. Read only."""

from __future__ import annotations

from flask import Blueprint, render_template, request
from flask.typing import ResponseReturnValue

from domain import history
from importer.service import database_is_empty
from repository import snapshots
from setup.auth import login_required
from setup.db import get_db
from setup.money import shown_gain

bp = Blueprint("history", __name__)

PAGE_SIZE = 50
_RANGE_NAMES = {"1m": "1 month", "6m": "6 months", "1y": "1 year", "all": "All"}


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
    found = history.window(every, key)
    rows = found.rows
    skipped = snapshots.skips(conn)
    context: dict[str, object] = {
        "range_key": key,
        "ranges": [(k, k.upper() if k != "all" else "All") for k in history.RANGES],
        "range_names": _RANGE_NAMES,
        "rows": rows,
        "skipped": skipped,
        "skipped_currencies": sorted({c for s in skipped for c in s.currencies}),
    }
    if not rows:
        return render_template(
            "history.html", offer_import=database_is_empty(conn), **context
        )

    first, last = rows[0], rows[-1]
    pages = (len(rows) + PAGE_SIZE - 1) // PAGE_SIZE
    page = min(_page_number(), pages)
    newest_first = rows[::-1][(page - 1) * PAGE_SIZE : page * PAGE_SIZE]
    periods = history.dividends(rows, found.baseline, key)
    # With no row before the range, the first row's total is where counting starts.
    counted_from = found.baseline or first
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
        missing=(last.date - first.date).days + 1 - len(rows),
        chart=history.chart(history.sample(rows)),
        periods=periods,
        dividend_total=shown_gain(
            last.dividends_collected, counted_from.dividends_collected
        ),
        table=[(r, history.gain(r), history.gain_ratio(r)) for r in newest_first],
        page=page,
        pages=pages,
        **context,
    )
