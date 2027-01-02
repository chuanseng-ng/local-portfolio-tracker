"""The transactions list, adding, editing and deleting, and undo."""

from __future__ import annotations

import json
import secrets
import sqlite3
from collections.abc import Mapping, Sequence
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

from domain.cash import CashEntry, balance
from domain.conversion import BASE_CURRENCY
from domain.ledger import LedgerError, Txn, compute_position
from repository import cash_entries, instruments, markets, transactions, undo_entries
from repository.transactions import TxnRow
from routes import cash_form, other_assets_form, saving
from routes.instrument_form import CATEGORIES
from routes.portfolio import (
    UNSENDABLE,
    plain,
    today,
    trade_total,
    written_off,
)
from routes.transaction_form import (
    MAX_NAME,
    MAX_REMARKS,
    NEW_INSTRUMENT,
    NOUNS,
    RATE_NEEDED,
    RATE_OFFERED,
    TYPES,
    UNDO_EXPIRY_FIRST,
    Change,
    cash_change,
    evaluate,
    find_row,
    is_id,
    parse_date,
    preview_payload,
    rate_is_far,
    rate_on_file,
    removal_error,
    removed_sentence,
    row_version,
    snapshot,
    stored_form,
)
from setup.auth import login_required
from setup.db import get_db
from setup.money import fmt_units

bp = Blueprint("transaction", __name__)

PAGE_SIZE = 50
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
        losses=written_off(conn, found[:PAGE_SIZE]),
        symbols={m.code: m.symbol for m in listed},
        markets=listed,
        labels=markets.labels(listed),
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
        "cash_record": "1",  # the owner's ledger holds every trade
        "type": "Buy",
        "instrument_id": chosen,
        "new_market": "SGD",
        "new_category": "Growth",
        "date": today().isoformat(),
    }


def _rate_note(
    form: Mapping[str, str], here: Mapping[str, Any], linked: Sequence[CashEntry]
) -> dict[str, Any]:
    """Where the rate in the field came from, said while it is still that one."""
    ratio = linked[0].conversion_ratio if linked else None
    saved = None if ratio is None else plain(ratio)
    offered = saved or here["rate"]
    day: date | None = here["day"]
    far = day is not None and rate_is_far(parse_date(form.get("date", "")), day)
    return {
        "shown": bool(offered) and form.get("cash_rate", "").strip() == offered,
        "saved": saved,
        "offered": offered,
        "day": day,
        "far": far and not saved,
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
    linked: list[CashEntry] = []
    if editing:
        assert editing.id is not None  # noqa: S101 - it was read from the database
        linked = cash_entries.for_transaction(conn, editing.id)
        cash_goes, cash_way = cash_change(-balance(linked))
        blocked = removal_error(conn, editing)
        history = transactions.list_for_instrument(conn, editing.instrument_id)
        delete = {
            "error": blocked,
            "cash_removed": removed_sentence(len(linked)) if linked else None,
            "cash_change": cash_goes,
            "cash_way": cash_way,
            "before": compute_position(history),
            "after": None
            if blocked
            else compute_position([t for t in history if t.id != editing.id]),
        }
    symbols = {m.code: m.symbol for m in listed}
    chosen = form.get("instrument_id", "")
    # Hidden markets are not offered; what was chosen on purpose, from its own
    # page, stays chosen.
    hidden = {m.code for m in listed if m.hidden}
    choices = [
        item
        for item in instruments.search(conn, "", limit=-1)
        if item.market_code not in hidden or str(item.id) == chosen
    ]
    # The market of whatever is chosen, to label the amounts with its currency.
    if editing:
        code = editing.market_code
    elif chosen == NEW_INSTRUMENT:
        code = form.get("new_market", "")
    else:
        code = next((i.market_code for i in choices if str(i.id) == chosen), "")
    # Each market's currency and rate on file, for the cash ledger's box.
    money: dict[str, dict[str, Any]] = {}
    for m in listed:
        found = rate_on_file(conn, m.currency)  # the base currency has none
        money[m.code] = {
            "currency": m.currency,
            "rate": "" if found is None else plain(found[0]),
            "day": None if found is None else found[1],
        }
    # An empty field is offered the rate on file, to be seen before it is used;
    # so is one that holds the rate of another currency.
    here = money.get(code, {"currency": "", "rate": "", "day": None})
    form = dict(form)
    stale = form.get("cash_rate_for") not in (None, "", here["currency"])
    if stale or not form.get("cash_rate"):
        form["cash_rate"] = here["rate"]
        if here["rate"] and errors.get("cash_rate") == RATE_NEEDED:
            errors["cash_rate"] = RATE_OFFERED
    return render_template(
        "transaction_form.html",
        form=form,
        cash_money=money,
        cash_here=here,
        rate_note=_rate_note(form, here, linked),
        base_currency=BASE_CURRENCY,
        errors=errors,
        # Before anything is typed there is no effect to show.
        preview=preview_payload(change) if change and editing else None,
        editing=editing,
        noun=NOUNS[editing.type] if editing else None,
        version=row_version(editing, linked) if editing else None,
        submission_id=lambda: secrets.token_urlsafe(16),  # one for each form
        latest_date=today().isoformat(),
        delete=delete,
        undo_expiry_first=UNDO_EXPIRY_FIRST,
        symbol=symbols.get(code, ""),
        symbols=symbols,
        types=TYPES,
        markets=[m for m in listed if not m.hidden],
        labels=markets.labels(listed),
        categories=CATEGORIES,
        max_name=MAX_NAME,
        max_remarks=MAX_REMARKS,
        choices=choices,
        new_value=NEW_INSTRUMENT,
    )


# --- saving once ------------------------------------------------------------


def _without_id(row: TxnRow | None) -> tuple[str, int]:
    """The form again, with an id to send it with; nothing is written.

    ``row`` is what is being changed or deleted, or None for a new one.
    """
    # Typed values go back only beside the version they were typed against.
    form: Mapping[str, str] = request.form
    if row and not _is_as_seen(row):
        form = stored_form(row, _linked(row))
    change = evaluate(get_db(), form, row)
    change.errors["form"] = UNSENDABLE
    return _form_page(form, change, row), 400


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
    cash_before: Sequence[CashEntry] = (),
) -> Response:
    """Commit a change, together with the way back from it and the form's id."""
    linked = cash_entries.for_transaction(conn, txn_id)
    entry = {
        "cash_before": [cash_form.snapshot(e) for e in cash_before],
        "cash_after": [cash_form.snapshot(e) for e in linked],
        "action": action,
        "id": txn_id,
        "instrument_id": instrument_id,
        "before": snapshot(before) if before else None,
        "after": snapshot(after) if after else None,
        "new_instrument": new_instrument,
    }
    return saving.finish(conn, url_for("transaction.index"), message, entry)


def _refuse_stale() -> Response:
    flash(
        "This transaction was changed or removed since you opened this page. "
        "Open it again from the list.",
        "error",
    )
    return redirect(url_for("transaction.index"))


def _linked(row: TxnRow) -> list[CashEntry]:
    """The cash entries a transaction wrote."""
    assert row.id is not None  # noqa: S101 - it was read from the database
    return cash_entries.for_transaction(get_db(), row.id)


def _is_as_seen(row: TxnRow | None) -> TypeGuard[TxnRow]:
    """Whether the row is still what the sender's page showed."""
    return row is not None and request.form.get("version") == row_version(
        row, _linked(row)
    )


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
    linked = cash_entries.for_transaction(conn, txn_id)
    # A rename since then is no change to the trade: its entries follow the
    # instrument, and are put back under the name it has now.
    instrument = instruments.get(conn, instrument_id)
    if instrument and instrument.expired_on:
        return UNDO_EXPIRY_FIRST
    named = {"related_asset": instrument.name} if instrument else {}
    # A deleted row is expected to be gone; any other, to be as it was left.
    if data["action"] != "delete" and (
        current is None
        or snapshot(current) != data["after"]
        or [cash_form.snapshot(e) | named for e in linked]
        != [stored | named for stored in data.get("cash_after", [])]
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
    if old is not None:  # deleting the row has taken its entries with it
        cash_entries.replace_for_transaction(conn, txn_id, [])
        for stored in data.get("cash_before", []):
            cash_form.put_back(conn, cash_form.restored(stored | named))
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
    data = json.loads(payload)
    if data["action"] == cash_form.DELETED:
        cash_form.put_back(conn, cash_form.restored(data["entry"]))
        problem, back = None, url_for("cash.index")
    elif data["action"] == other_assets_form.DELETED_FUND:
        twins = data.get("twins", 0)
        problem = other_assets_form.put_fund_back(conn, data["item"], twins)
        back = url_for("other_assets.index")
    elif data["action"] == other_assets_form.DELETED_BALANCE:
        twins = data.get("twins", 0)
        problem = other_assets_form.put_balance_back(conn, data["item"], twins)
        back = url_for("other_assets.index")
    else:
        problem = _take_back(conn, data)  # writes only if it can
        back = url_for("transaction.index")
    if problem == UNDO_EXPIRY_FIRST:
        # Not used up: it works once the expiry is undone.
        conn.rollback()
        flash(problem, "error")
        return redirect(back)
    conn.commit()
    session.pop(saving.UNDO_KEY, None)
    flash(problem, "error") if problem else flash("Undone.")
    return redirect(back)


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
    if saving.submission_id() is None:
        return _without_id(None)
    conn = get_db()
    # Nothing else may write between the check and the save.
    conn.execute("BEGIN IMMEDIATE")
    if answer := saving.repeated(conn):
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
    cash_entries.replace_for_transaction(conn, txn_id, change.cash)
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


def _refuse_closing(txn_id: int) -> None:
    """The entry an expiry wrote goes only by undoing the expiry."""
    row = find_row(get_db(), str(txn_id))
    if row and row.closing:
        abort(404)


@bp.get("/transactions/<int:txn_id>/edit")
@login_required
def edit(txn_id: int) -> ResponseReturnValue:
    row = _row_or_404(txn_id)
    if row.closing:
        return render_template("closing_entry.html", txn=row)
    form = stored_form(row, _linked(row))
    return _form_page(form, evaluate(get_db(), form, row), row)


@bp.post("/transactions/<int:txn_id>/edit")
@login_required
def save(txn_id: int) -> ResponseReturnValue:
    _refuse_closing(txn_id)
    conn = get_db()
    if saving.submission_id() is None:
        row = find_row(conn, str(txn_id))
        return _without_id(row) if row else _refuse_stale()
    conn.execute("BEGIN IMMEDIATE")
    if answer := saving.repeated(conn):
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
    cash_entries.replace_for_transaction(conn, txn_id, change.cash)
    return _commit(
        conn,
        _done(change.txn, "updated"),
        "edit",
        txn_id,
        row.instrument_id,
        before=row,
        after=transactions.get(conn, txn_id),
        cash_before=change.cash_before,
    )


@bp.post("/transactions/<int:txn_id>/delete")
@login_required
def delete(txn_id: int) -> ResponseReturnValue:
    _refuse_closing(txn_id)
    conn = get_db()
    if saving.submission_id() is None:
        row = find_row(conn, str(txn_id))
        return _without_id(row) if row else _refuse_stale()
    conn.execute("BEGIN IMMEDIATE")
    if answer := saving.repeated(conn):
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
    linked = _linked(row)
    transactions.delete(conn, txn_id)  # its cash entries go with it
    return _commit(
        conn,
        _done(row, "deleted"),
        "delete",
        txn_id,
        row.instrument_id,
        before=row,
        cash_before=linked,
    )


# --- for the form's script --------------------------------------------------


@bp.get("/api/instruments")
@login_required
def search() -> ResponseReturnValue:
    conn = get_db()
    hidden = {m.code for m in markets.list_markets(conn) if m.hidden}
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
        if item.market_code not in hidden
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
        if editing is None or editing.closing:
            abort(404)
    return preview_payload(evaluate(conn, form, editing))
