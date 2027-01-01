"""The transactions list, adding, editing and deleting, and undo."""

from __future__ import annotations

import secrets
import sqlite3
from collections.abc import Mapping
from datetime import date
from decimal import Decimal
from typing import Any

from flask import (
    Blueprint,
    abort,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from flask.typing import ResponseReturnValue

from domain.ledger import LedgerError, Txn, compute_position
from repository import instruments, markets, transactions
from repository.transactions import TxnRow
from routes.instrument_routes import CATEGORIES
from routes.portfolio import MARKET_LABELS, trade_total
from routes.transaction_form import (
    MAX_NAME,
    MAX_REMARKS,
    NEW_INSTRUMENT,
    TYPES,
    Change,
    evaluate,
    find_row,
    preview_payload,
    removal_error,
    stored_form,
)
from setup.auth import login_required
from setup.db import get_db
from setup.money import fmt_units

bp = Blueprint("transaction", __name__)

PAGE_SIZE = 50
_UNDO_KEY = "undo"
_MAX_QUERY = 100


# --- the list ---------------------------------------------------------------


def _number_arg(name: str, largest: int) -> int | None:
    text = request.args.get(name, "")
    if not (text.isascii() and text.isdigit() and len(text) <= 19):
        return None
    number = int(text)
    return number if number <= largest else None


@bp.get("/transactions")
@login_required
def index() -> ResponseReturnValue:
    conn = get_db()
    listed = markets.list_markets(conn)
    market = request.args.get("market")
    if market not in {m.code for m in listed}:
        market = None
    kind = request.args.get("type")
    if kind not in TYPES:
        kind = None
    instrument = _number_arg("instrument", 2**63 - 1)
    year = _number_arg("year", 9999)
    page = max(_number_arg("page", 10**9) or 1, 1)
    # One more than a page shows whether there is another.
    found = transactions.list_filtered(
        conn,
        market_code=market,
        instrument_id=instrument,
        type=kind,
        year=year,
        limit=PAGE_SIZE + 1,
        offset=(page - 1) * PAGE_SIZE,
    )
    filters = {
        "market": market,
        "instrument": instrument,
        "type": kind,
        "year": year,
    }
    active = {name: value for name, value in filters.items() if value is not None}
    return render_template(
        "transactions.html",
        rows=[(txn, trade_total(txn)) for txn in found[:PAGE_SIZE]],
        symbols={m.code: m.symbol for m in listed},
        markets=listed,
        labels=MARKET_LABELS,
        names=instruments.search(conn, "", limit=-1),
        types=TYPES,
        years=transactions.years(conn),
        filters=filters,
        active=active,
        page=page,
        has_next=len(found) > PAGE_SIZE,
    )


# --- the form ---------------------------------------------------------------


def _blank_form() -> dict[str, str]:
    chosen = request.args.get("instrument", "")
    return {
        "type": "Buy",
        "instrument_id": chosen,
        "new_market": "SGD",
        "new_category": "Growth",
        "date": date.today().isoformat(),
    }


def _form_page(
    form: Mapping[str, str],
    change: Change | None,
    editing: TxnRow | None,
) -> str:
    conn = get_db()
    errors = change.errors if change else {}
    listed = markets.list_markets(conn)
    delete = None
    if editing:
        blocked = removal_error(conn, editing)
        history = transactions.list_for_instrument(conn, editing.instrument_id)
        delete = {
            "error": blocked,
            "before": compute_position(history),
            "after": None
            if blocked
            else compute_position([t for t in history if t.id != editing.id]),
        }
    symbols = {m.code: m.symbol for m in listed}
    choices = instruments.search(conn, "", limit=-1)
    chosen = form.get("instrument_id", "")
    # The market of whatever is chosen, to label the amounts with its currency.
    if editing:
        code = editing.market_code
    elif chosen == NEW_INSTRUMENT:
        code = form.get("new_market", "")
    else:
        code = next((i.market_code for i in choices if str(i.id) == chosen), "")
    return render_template(
        "transaction_form.html",
        form=form,
        errors=errors,
        # Before anything is typed there is no effect to show.
        preview=preview_payload(change) if change and editing else None,
        editing=editing,
        delete=delete,
        symbol=symbols.get(code, ""),
        symbols=symbols,
        types=TYPES,
        markets=listed,
        labels=MARKET_LABELS,
        categories=CATEGORIES,
        max_name=MAX_NAME,
        max_remarks=MAX_REMARKS,
        choices=choices,
        new_value=NEW_INSTRUMENT,
    )


# --- undo -------------------------------------------------------------------


def _snapshot(row: TxnRow) -> dict[str, str | None]:
    return {
        "date": row.date.isoformat(),
        "type": row.type,
        "units": str(row.units),
        "price": str(row.price),
        "fees": str(row.fees),
        "split_ratio": None if row.split_ratio is None else str(row.split_ratio),
        "remarks": row.remarks,
    }


def _restored(snapshot: Mapping[str, Any], txn_id: int) -> Txn:
    ratio = snapshot["split_ratio"]
    return Txn(
        id=txn_id,
        date=date.fromisoformat(snapshot["date"]),
        type=snapshot["type"],
        units=Decimal(snapshot["units"]),
        price=Decimal(snapshot["price"]),
        fees=Decimal(snapshot["fees"]),
        split_ratio=None if ratio is None else Decimal(ratio),
    )


def _remember(
    action: str,
    txn_id: int,
    instrument_id: int,
    *,
    before: TxnRow | None = None,
    after: TxnRow | None = None,
    new_instrument: bool = False,
) -> None:
    """Keep what is needed to take back the latest change, and only that."""
    session[_UNDO_KEY] = {
        "token": secrets.token_urlsafe(8),
        "action": action,
        "id": txn_id,
        "instrument_id": instrument_id,
        "before": _snapshot(before) if before else None,
        "after": _snapshot(after) if after else None,
        "new_instrument": new_instrument,
    }


def _take_back(conn: sqlite3.Connection, data: Mapping[str, Any]) -> str | None:
    """Reverse one change, or say why it can no longer be reversed."""
    txn_id: int = data["id"]
    instrument_id: int = data["instrument_id"]
    current = transactions.get(conn, txn_id)
    # A deleted row is expected to be gone; any other, to be as it was left.
    if data["action"] != "delete" and (
        current is None or _snapshot(current) != data["after"]
    ):
        return "Cannot undo: that transaction has changed since."

    history = [
        t
        for t in transactions.list_for_instrument(conn, instrument_id)
        if data["action"] == "delete" or t.id != txn_id
    ]
    old = _restored(data["before"], txn_id) if data["before"] else None
    try:
        compute_position([*history, old] if old else history)
    except LedgerError as error:
        return f"Cannot undo: later transactions depend on it. {error.message}"

    if old is None:
        transactions.delete(conn, txn_id)
        if data["new_instrument"]:
            instruments.delete_if_unused(conn, instrument_id)
    elif data["action"] == "edit":
        transactions.update(conn, txn_id, old, data["before"]["remarks"])
    else:
        transactions.insert(conn, instrument_id, old, data["before"]["remarks"])
    return None


@bp.post("/transactions/undo")
@login_required
def undo() -> ResponseReturnValue:
    data = session.get(_UNDO_KEY)
    # The token stops an old page from undoing a newer change.
    if not data or request.form.get("token") != data["token"]:
        flash("Nothing to undo", "error")
        return redirect(url_for("transaction.index"))
    session.pop(_UNDO_KEY)
    conn = get_db()
    conn.execute("BEGIN IMMEDIATE")
    problem = _take_back(conn, data)
    if problem:
        conn.rollback()
        flash(problem, "error")
    else:
        conn.commit()
        flash("Undone")
    return redirect(url_for("transaction.index"))


# --- adding, editing, deleting ----------------------------------------------


def _describe(txn: Txn, name: str) -> str:
    units = "" if txn.type == "Split" else f"{fmt_units(txn.units)} "
    return f"{txn.type} {units}{name}"


@bp.get("/transactions/new")
@login_required
def new() -> ResponseReturnValue:
    return _form_page(_blank_form(), None, None)


@bp.post("/transactions/new")
@login_required
def create() -> ResponseReturnValue:
    conn = get_db()
    # Nothing else may write between the check and the save.
    conn.execute("BEGIN IMMEDIATE")
    change = evaluate(conn, request.form)
    if change.errors or change.txn is None:
        conn.rollback()
        return _form_page(request.form, change, None)
    if change.new_instrument:
        name = change.new_instrument.name
        instrument_id = instruments.create(conn, **vars(change.new_instrument))
    else:
        assert change.instrument  # noqa: S101 - no errors, so one was found
        name, instrument_id = change.instrument.name, change.instrument.id
    txn_id = transactions.insert(conn, instrument_id, change.txn, change.remarks)
    saved = transactions.get(conn, txn_id)
    conn.commit()
    _remember(
        "add",
        txn_id,
        instrument_id,
        after=saved,
        new_instrument=change.new_instrument is not None,
    )
    flash(f"Added {_describe(change.txn, name)}", "undo")
    return redirect(url_for("transaction.index"))


def _row_or_404(txn_id: int) -> TxnRow:
    row = find_row(get_db(), str(txn_id))
    if row is None:
        abort(404)
    return row


@bp.get("/transactions/<int:txn_id>/edit")
@login_required
def edit(txn_id: int) -> ResponseReturnValue:
    row = _row_or_404(txn_id)
    form = stored_form(row)
    return _form_page(form, evaluate(get_db(), form, row), row)


@bp.post("/transactions/<int:txn_id>/edit")
@login_required
def save(txn_id: int) -> ResponseReturnValue:
    conn = get_db()
    conn.execute("BEGIN IMMEDIATE")
    row = _row_or_404(txn_id)
    change = evaluate(conn, request.form, row)
    if change.errors or change.txn is None:
        conn.rollback()
        return _form_page(request.form, change, row)
    transactions.update(conn, row.id or 0, change.txn, change.remarks)
    saved = transactions.get(conn, txn_id)
    conn.commit()
    _remember("edit", txn_id, row.instrument_id, before=row, after=saved)
    flash(f"Saved {_describe(change.txn, row.instrument_name)}", "undo")
    return redirect(url_for("transaction.index"))


@bp.post("/transactions/<int:txn_id>/delete")
@login_required
def delete(txn_id: int) -> ResponseReturnValue:
    conn = get_db()
    conn.execute("BEGIN IMMEDIATE")
    row = _row_or_404(txn_id)
    problem = removal_error(conn, row)
    if problem:
        conn.rollback()
        flash(problem, "error")
        return redirect(url_for("transaction.edit", txn_id=txn_id))
    transactions.delete(conn, txn_id)
    conn.commit()
    _remember("delete", txn_id, row.instrument_id, before=row)
    flash(f"Deleted {_describe(row, row.instrument_name)}", "undo")
    return redirect(url_for("transaction.index"))


# --- for the form's script --------------------------------------------------


@bp.get("/api/instruments")
@login_required
def search() -> ResponseReturnValue:
    conn = get_db()
    found = instruments.search(
        conn,
        request.args.get("q", "").strip()[:_MAX_QUERY],
        request.args.get("market") or None,
    )
    return [
        {
            "id": item.id,
            "name": item.name,
            "market_code": item.market_code,
            "units": fmt_units(
                compute_position(transactions.list_for_instrument(conn, item.id)).units
            ),
        }
        for item in found
    ]


@bp.post("/api/transactions/preview")
@login_required
def preview() -> ResponseReturnValue:
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        abort(400)
    form = {key: value for key, value in body.items() if isinstance(value, str)}
    conn = get_db()
    editing = None
    if form.get("txn_id"):
        editing = find_row(conn, form["txn_id"])
        if editing is None:
            abort(404)
    return preview_payload(evaluate(conn, form, editing))
