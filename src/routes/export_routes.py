"""The export page and its two downloads. Read only."""

from __future__ import annotations

from collections.abc import Callable, Sequence

from flask import (
    Blueprint,
    Response,
    current_app,
    redirect,
    render_template,
    request,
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
# What a browser says of a request made by this app, or by the owner's own hand.
_OWN_REQUESTS = (None, "same-origin", "none")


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


def _download(
    write: Callable[[Sequence[Sheet]], bytes], ending: str, mimetype: str
) -> ResponseReturnValue:
    # The file is everything the owner has: another site cannot read it, but
    # must not be able to put a copy in their downloads either.
    if request.headers.get("Sec-Fetch-Site") not in _OWN_REQUESTS:
        return redirect(url_for("export.show"))
    config: Config = current_app.extensions["portfolio_config"]
    now = clock.utc_now().astimezone(config.timezone)
    response = Response(write(service.collect(get_db(), now)), mimetype=mimetype)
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
    return render_template("export.html", holds=_holds(service.counts(get_db())))


@bp.get("/export/portfolio.xlsx")
@login_required
def workbook() -> ResponseReturnValue:
    return _download(to_xlsx, "xlsx", _XLSX)


@bp.get("/export/portfolio.zip")
@login_required
def csv_files() -> ResponseReturnValue:
    return _download(to_zip, "zip", "application/zip")
