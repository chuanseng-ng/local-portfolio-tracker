"""The export page and its two downloads. Read only."""

from __future__ import annotations

from collections.abc import Callable, Sequence

from flask import (
    Blueprint,
    Response,
    current_app,
    redirect,
    render_template,
    url_for,
)
from flask.typing import ResponseReturnValue

from export import service
from export.archive import to_zip
from export.model import Sheet
from export.workbook import to_xlsx
from setup import clock
from setup.auth import login_required
from setup.config import Config
from setup.db import get_db

bp = Blueprint("export", __name__)

_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
# The seconds a refused export is told to leave before it asks again.
RETRY_AFTER_SECONDS = 5


def _number(count: int, one: str, many: str) -> str:
    return f"{count:,} {one if count == 1 else many}"


def _holds(counts: dict[str, int]) -> str | None:
    """What the owner has recorded, for the page's first sentence."""
    owned = ("instruments", "transactions", "cash_entries", "snapshots")
    others = ("manual_holdings", "retirement_balances")
    if not any(counts[table] for table in owned + others):
        return None
    return (
        f"{_number(counts['instruments'], 'instrument', 'instruments')}, "
        f"{_number(counts['transactions'], 'transaction', 'transactions')}, "
        f"{_number(counts['cash_entries'], 'cash entry', 'cash entries')} and "
        f"{_number(counts['snapshots'], 'day of history', 'days of history')}"
    )


def _page(error: str | None = None) -> str:
    return render_template(
        "export.html", holds=_holds(service.counts(get_db())), error=error
    )


def _download(
    write: Callable[[Sequence[Sheet]], bytes],
    ending: str,
    mimetype: str,
    *,
    restorable: bool = False,
) -> ResponseReturnValue:
    config: Config = current_app.extensions["portfolio_config"]
    now = clock.utc_now().astimezone(config.timezone)
    try:
        data = service.build(
            get_db(),
            now,
            write,
            restorable=restorable,
            job_time=config.daily_job_time,
        )
    except service.Busy:
        page = _page("Another export is still running. Try again in a moment.")
        return page, 503, {"Retry-After": str(RETRY_AFTER_SECONDS)}
    response = Response(data, mimetype=mimetype)
    response.headers.set(
        "Content-Disposition",
        "attachment",
        filename=f"portfolio-export-{now.date().isoformat()}.{ending}",
    )
    response.headers["Cache-Control"] = "no-store"
    return response


@bp.get("/export")
@login_required
def show() -> ResponseReturnValue:
    return _page()


# The downloads are POSTs, which need the token of the app's own form: the file
# is everything the owner has, and another site must not be able to put a copy
# in their downloads. A link or bookmark, and a login that had run out, end on
# the page.
@bp.get("/export/portfolio.xlsx")
@bp.get("/export/portfolio.zip")
@login_required
def link() -> ResponseReturnValue:
    return redirect(url_for("export.show"))


@bp.post("/export/portfolio.xlsx")
@login_required
def workbook() -> ResponseReturnValue:
    return _download(to_xlsx, "xlsx", _XLSX)


@bp.post("/export/portfolio.zip")
@login_required
def csv_files() -> ResponseReturnValue:
    return _download(to_zip, "zip", "application/zip", restorable=True)
