"""The transactions list, adding, editing and deleting, and undo."""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import sqlite3
from collections.abc import Mapping
from datetime import date
from decimal import Decimal
from typing import Any, TypeGuard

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
from werkzeug.wrappers import Response

from domain.ledger import LedgerError, Txn, compute_position
from repository import instruments, markets, submissions, transactions, undo_entries
from repository.transactions import TxnRow
from routes.instrument_routes import CATEGORIES
from routes.portfolio import MARKET_LABELS, today, trade_total
from routes.transaction_form import (
    MAX_NAME,
    MAX_REMARKS,
    NEW_INSTRUMENT,
    NOUNS,
    TYPES,
    Change,
    evaluate,
    find_row,
    is_id,
    preview_payload,
    removal_error,
    row_version,
    snapshot,
    stored_form,
)
from setup.auth import login_required
from setup.db import get_db
from setup.money import fmt_units

bp = Blueprint("transaction", __name__)

PAGE_SIZE = 50
_UNDO_KEY = "undo"
_MAX_QUERY = 100
_SUBMISSION_ID = re.compile(r"[A-Za-z0-9_-]{16,64}")
_UNSENDABLE = "This form could not be submitted. Reload the page and try again."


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
        "date": today().isoformat(),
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
        noun=NOUNS[editing.type] if editing else None,
        version=row_version(editing) if editing else None,
        submission_id=lambda: secrets.token_urlsafe(16),  # one for each form
        latest_date=today().isoformat(),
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


# --- saving once ------------------------------------------------------------


def _submission_id() -> str | None:
    """The one-time id of the form that was sent."""
    sent = request.form.get("submission_id", "")
    return sent if _SUBMISSION_ID.fullmatch(sent) else None


def _without_id(row: TxnRow | None) -> tuple[str, int]:
    """The form again, with an id to send it with; nothing is written.

    ``row`` is what is being changed or deleted, or None for a new one.
    """
    # Typed values go back only beside the version they were typed against.
    form: Mapping[str, str] = request.form
    if row and not _is_as_seen(row):
        form = stored_form(row)
    change = evaluate(get_db(), form, row)
    change.errors["form"] = _UNSENDABLE
    return _form_page(form, change, row), 400


def _digest() -> str:
    """Of the values sent, to tell a repeat from a changed form."""
    sent = sorted(item for item in request.form.items() if item[0] != "csrf_token")
    return hashlib.sha256(json.dumps(sent).encode()).hexdigest()


def _repeated(conn: sqlite3.Connection) -> Response | None:
    """The answer to a form that has been saved already, if this one has."""
    sent = _submission_id()
    url = submissions.result_of(conn, sent) if sent else None
    if url is None:
        return None
    kept = undo_entries.latest(conn)
    conn.rollback()
    token, data = (kept[0], json.loads(kept[1])) if kept else ("", None)
    if data and data["submission_id"] == sent:
        if data["digest"] != _digest():
            flash(
                "That form was already saved, so this change was not. "
                "Open it again to make it.",
                "error",
            )
        # The first answer, and its cookie, may never have arrived.
        session[_UNDO_KEY] = token
        flash(data["message"], "undo")
    else:
        flash("That form was already saved; nothing more was changed.")
    return redirect(url)


def _commit(
    conn: sqlite3.Connection,
    message: str,
    action: str,
    txn_id: int,
    instrument_id: int,
    *,
    before: TxnRow | None = None,
    after: TxnRow | None = None,
    new_instrument: bool = False,
) -> Response:
    """Commit a change, together with the way back from it and the form's id."""
    sent = _submission_id()
    assert sent  # noqa: S101 - every caller has refused a form without one
    token = secrets.token_urlsafe(16)
    entry = {
        "action": action,
        "id": txn_id,
        "instrument_id": instrument_id,
        "before": snapshot(before) if before else None,
        "after": snapshot(after) if after else None,
        "new_instrument": new_instrument,
        "message": message,
        "submission_id": sent,
        "digest": _digest(),
    }
    undo_entries.keep(conn, token, json.dumps(entry))
    url = url_for("transaction.index")
    submissions.record(conn, sent, url)
    conn.commit()
    session[_UNDO_KEY] = token
    flash(message, "undo")
    return redirect(url)


def _refuse_stale() -> Response:
    flash(
        "This transaction was changed or removed since you opened this page. "
        "Open it again from the list.",
        "error",
    )
    return redirect(url_for("transaction.index"))


def _is_as_seen(row: TxnRow | None) -> TypeGuard[TxnRow]:
    """Whether the row is still what the sender's page showed."""
    return row is not None and request.form.get("version") == row_version(row)


# --- undo -------------------------------------------------------------------


def _restored(stored: Mapping[str, Any], txn_id: int) -> Txn:
    def number(name: str) -> Decimal | None:
        return None if stored[name] is None else Decimal(stored[name])

    return Txn(
        id=txn_id,
        date=date.fromisoformat(stored["date"]),
        type=stored["type"],
        units=Decimal(stored["units"]),
        price=Decimal(stored["price"]),
        fees=Decimal(stored["fees"]),
        split_ratio=number("split_ratio"),
        split_new=number("split_new"),
        split_old=number("split_old"),
    )


def _take_back(conn: sqlite3.Connection, data: Mapping[str, Any]) -> str | None:
    """Reverse one change, or say why it can no longer be reversed."""
    txn_id: int = data["id"]
    instrument_id: int = data["instrument_id"]
    current = transactions.get(conn, txn_id)
    # A deleted row is expected to be gone; any other, to be as it was left.
    if data["action"] != "delete" and (
        current is None or snapshot(current) != data["after"]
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
        transactions.insert(
            conn,
            instrument_id,
            old,
            data["before"]["remarks"],
            created_at=data["before"]["created_at"],
        )
    return None


@bp.post("/transactions/undo")
@login_required
def undo() -> ResponseReturnValue:
    conn = get_db()
    conn.execute("BEGIN IMMEDIATE")
    # Taken in the same transaction as the write, so it can be used once; only
    # the latest is kept, so an old page cannot undo a newer change.
    payload = undo_entries.take(conn, request.form.get("token", ""))
    if payload is None:
        conn.rollback()
        flash("Nothing to undo.", "error")
        return redirect(url_for("transaction.index"))
    problem = _take_back(conn, json.loads(payload))  # writes only if it can
    conn.commit()
    session.pop(_UNDO_KEY, None)
    flash(problem, "error") if problem else flash("Undone.")
    return redirect(url_for("transaction.index"))


# --- adding, editing, deleting ----------------------------------------------


def _done(txn: Txn, how: str) -> str:
    """The confirmation, in the button's own word: "Sale saved."."""
    return f"{NOUNS[txn.type].capitalize()} {how}."


@bp.get("/transactions/new")
@login_required
def new() -> ResponseReturnValue:
    return _form_page(_blank_form(), None, None)


@bp.post("/transactions/new")
@login_required
def create() -> ResponseReturnValue:
    if _submission_id() is None:
        return _without_id(None)
    conn = get_db()
    # Nothing else may write between the check and the save.
    conn.execute("BEGIN IMMEDIATE")
    if answer := _repeated(conn):
        return answer
    change = evaluate(conn, request.form)
    if change.errors or change.txn is None:
        conn.rollback()
        return _form_page(request.form, change, None)
    if change.new_instrument:
        instrument_id = instruments.create(conn, **vars(change.new_instrument))
    else:
        assert change.instrument  # noqa: S101 - no errors, so one was found
        instrument_id = change.instrument.id
    txn_id = transactions.insert(conn, instrument_id, change.txn, change.remarks)
    return _commit(
        conn,
        _done(change.txn, "saved"),
        "add",
        txn_id,
        instrument_id,
        after=transactions.get(conn, txn_id),
        new_instrument=change.new_instrument is not None,
    )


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
    if _submission_id() is None:
        row = find_row(conn, str(txn_id))
        return _without_id(row) if row else _refuse_stale()
    conn.execute("BEGIN IMMEDIATE")
    if answer := _repeated(conn):
        return answer
    row = find_row(conn, str(txn_id))
    if not _is_as_seen(row):
        conn.rollback()
        return _refuse_stale()
    change = evaluate(conn, request.form, row)
    if change.errors or change.txn is None:
        conn.rollback()
        return _form_page(request.form, change, row)
    transactions.update(conn, txn_id, change.txn, change.remarks)
    return _commit(
        conn,
        _done(change.txn, "updated"),
        "edit",
        txn_id,
        row.instrument_id,
        before=row,
        after=transactions.get(conn, txn_id),
    )


@bp.post("/transactions/<int:txn_id>/delete")
@login_required
def delete(txn_id: int) -> ResponseReturnValue:
    conn = get_db()
    if _submission_id() is None:
        row = find_row(conn, str(txn_id))
        return _without_id(row) if row else _refuse_stale()
    conn.execute("BEGIN IMMEDIATE")
    if answer := _repeated(conn):
        return answer
    row = find_row(conn, str(txn_id))
    if not _is_as_seen(row):
        conn.rollback()
        return _refuse_stale()
    problem = removal_error(conn, row)
    if problem:
        conn.rollback()
        flash(problem, "error")
        return redirect(url_for("transaction.edit", txn_id=txn_id))
    transactions.delete(conn, txn_id)
    return _commit(
        conn,
        _done(row, "deleted"),
        "delete",
        txn_id,
        row.instrument_id,
        before=row,
    )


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
    try:
        # JSON can carry half of a character pair, which cannot be stored.
        "".join(form.values()).encode()
    except UnicodeEncodeError:
        abort(400)
    conn = get_db()
    editing = None
    if form.get("txn_id"):
        if not is_id(form["txn_id"]):
            abort(400)
        editing = find_row(conn, form["txn_id"])
        if editing is None:
            abort(404)
    return preview_payload(evaluate(conn, form, editing))
