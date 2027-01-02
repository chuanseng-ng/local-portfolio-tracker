"""Marking a holding as expired, as an option that ran out, and undoing that.

Each has a page that says what saving will do. Expiring writes a sale of every
unit at nothing, marked as closing the position, so that the cost becomes a
realised loss. No money moves, so the cash ledger is left alone.
"""

from __future__ import annotations

import hashlib
import secrets
import sqlite3
from decimal import Decimal

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask.typing import ResponseReturnValue

from domain.ledger import Txn, compute_position
from repository import instruments, markets, transactions
from repository.instruments import Instrument
from routes import saving
from routes.portfolio import UNSENDABLE, today
from routes.transaction_form import parse_date
from setup.auth import login_required
from setup.db import get_db

bp = Blueprint("expiry", __name__)

NOTE = "Expired"  # the closing entry's
_CHANGED = (
    "This holding has changed since you opened this page. "
    "Check the figures and save again."
)


def _find(conn: sqlite3.Connection, instrument_id: int) -> Instrument:
    # SQLite cannot even be asked about a number beyond 64 bits.
    found = instruments.get(conn, instrument_id) if instrument_id < 2**63 else None
    if found is None:
        abort(404)
    return found


def _version(history: list[Txn]) -> str:
    """Changes when anything the page's figures were worked out from does."""
    return hashlib.sha256(repr(history).encode()).hexdigest()[:32]


def _back(instrument: Instrument, said: str = "") -> ResponseReturnValue:
    if said:
        flash(said)
    return redirect(url_for("instrument.show", instrument_id=instrument.id))


def _not_to_expire(conn: sqlite3.Connection, instrument: Instrument) -> str | None:
    """Why it cannot be marked as expired, if it cannot."""
    if day := instrument.expired_on:
        return f"This already expired on {day.day} {day:%b %Y}."
    history = transactions.list_for_instrument(conn, instrument.id)
    if not compute_position(history).units:
        return "Nothing is held, so there is nothing to expire."
    return None


def _in_the_way(conn: sqlite3.Connection, instrument: Instrument) -> str | None:
    """Why the expiry cannot be undone, if it cannot."""
    day = instrument.expired_on
    assert day  # noqa: S101 - only asked of an expired one
    closing = transactions.closing_of(conn, instrument.id)
    history = transactions.list_for_instrument(conn, instrument.id)
    if closing and history[-1].id != closing.id:
        return f"Remove the transactions after {day.day} {day:%b %Y} first."
    return None


def _page(
    conn: sqlite3.Connection,
    instrument: Instrument,
    *,
    undoing: bool,
    day: str = "",
    errors: dict[str, str] | None = None,
) -> str:
    history = transactions.list_for_instrument(conn, instrument.id)
    closing = transactions.closing_of(conn, instrument.id) if undoing else None
    # What is held, or what undoing puts back.
    position = compute_position(
        [t for t in history if closing is None or t.id != closing.id]
    )
    market = next(
        m for m in markets.list_markets(conn) if m.code == instrument.market_code
    )
    return render_template(
        "expiry.html",
        instrument=instrument,
        symbol=market.symbol,
        position=position,
        undoing=undoing,
        blocked=_in_the_way(conn, instrument) if undoing else None,
        day=day,
        latest_date=today().isoformat(),
        errors=errors or {},
        version=_version(history),
        submission_id=secrets.token_urlsafe(16),
    )


@bp.get("/instruments/<int:instrument_id>/expire")
@login_required
def confirm(instrument_id: int) -> ResponseReturnValue:
    conn = get_db()
    instrument = _find(conn, instrument_id)
    if problem := _not_to_expire(conn, instrument):
        return _back(instrument, problem)
    return _page(conn, instrument, undoing=False, day=today().isoformat())


@bp.post("/instruments/<int:instrument_id>/expire")
@login_required
def expire(instrument_id: int) -> ResponseReturnValue:
    conn = get_db()
    instrument = _find(conn, instrument_id)
    typed = request.form.get("date", "").strip()
    if saving.submission_id() is None:
        if problem := _not_to_expire(conn, instrument):
            return _back(instrument, problem)
        errors = {"form": UNSENDABLE}
        return _page(conn, instrument, undoing=False, day=typed, errors=errors), 400
    # Nothing else may write between the check and the save.
    conn.execute("BEGIN IMMEDIATE")
    if answer := saving.repeated(conn):
        return answer
    instrument = _find(conn, instrument_id)
    if problem := _not_to_expire(conn, instrument):
        conn.rollback()
        return _back(instrument, problem)

    history = transactions.list_for_instrument(conn, instrument.id)
    latest = history[-1].date
    day = parse_date(typed)
    errors = {}
    if day is None:
        errors["date"] = "Enter a date"
    elif day > today():
        errors["date"] = "Date cannot be in the future"
    elif day < latest:
        errors["date"] = (
            "The date cannot be before the latest transaction, "
            f"on {latest.day} {latest:%b %Y}."
        )
    if request.form.get("version") != _version(history):
        errors["form"] = _CHANGED
    if errors or day is None:
        conn.rollback()
        return _page(conn, instrument, undoing=False, day=typed, errors=errors)

    units = compute_position(history).units
    closing = Txn(None, day, "Sell", units, Decimal(0), Decimal(0), None)
    transactions.insert(conn, instrument.id, closing, NOTE, closing="expiry")
    instruments.set_expired(conn, instrument.id, day)
    url = url_for("instrument.show", instrument_id=instrument.id)
    return saving.finish(conn, url, "Marked as expired.")


@bp.get("/instruments/<int:instrument_id>/unexpire")
@login_required
def confirm_undo(instrument_id: int) -> ResponseReturnValue:
    conn = get_db()
    instrument = _find(conn, instrument_id)
    if not instrument.expired_on:
        return _back(instrument, "This is not marked as expired.")
    return _page(conn, instrument, undoing=True)


@bp.post("/instruments/<int:instrument_id>/unexpire")
@login_required
def unexpire(instrument_id: int) -> ResponseReturnValue:
    conn = get_db()
    instrument = _find(conn, instrument_id)
    if saving.submission_id() is None:
        if not instrument.expired_on:
            return _back(instrument, "This is not marked as expired.")
        errors = {"form": UNSENDABLE}
        return _page(conn, instrument, undoing=True, errors=errors), 400
    conn.execute("BEGIN IMMEDIATE")
    if answer := saving.repeated(conn):
        return answer
    instrument = _find(conn, instrument_id)
    if not instrument.expired_on:
        conn.rollback()
        return _back(instrument, "This is not marked as expired.")
    history = transactions.list_for_instrument(conn, instrument.id)
    errors = {}
    if request.form.get("version") != _version(history):
        errors["form"] = _CHANGED
    if errors or _in_the_way(conn, instrument):
        conn.rollback()
        # What is in the way is said by the page itself.
        return _page(conn, instrument, undoing=True, errors=errors)
    if closing := transactions.closing_of(conn, instrument.id):
        assert closing.id is not None  # noqa: S101 - it was read from the database
        transactions.delete(conn, closing.id)
    instruments.set_expired(conn, instrument.id, None)
    url = url_for("instrument.show", instrument_id=instrument.id)
    return saving.finish(conn, url, "Expiry undone.")
