"""The Markets page: which markets there are, and in what order."""

from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
from collections.abc import Mapping

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask.typing import ResponseReturnValue
from werkzeug.wrappers import Response

from domain import market_rules as rules
from domain.currencies import COMMON
from repository import markets, settings
from repository.markets import Market, Recorded
from routes import saving
from routes.portfolio import UNSENDABLE, today
from setup.auth import login_required
from setup.db import get_db

bp = Blueprint("market", __name__)

CHANGED = (
    "This market was changed or removed since you opened this page. Open it "
    "again from the list."
)


def _version(market: Market) -> str:
    said = [market.label, market.currency, market.symbol]
    return hashlib.sha256(json.dumps(said).encode()).hexdigest()[:16]


def _found(conn: sqlite3.Connection, code: str) -> Market:
    market = markets.get(conn, code)
    if market is None:
        abort(404)
    return market


def _back() -> Response:
    return redirect(url_for("market.index"))


def _refused(message: str) -> Response:
    flash(message, "error")
    return _back()


def _changed(
    conn: sqlite3.Connection, message: str, url: str | None = None
) -> ResponseReturnValue:
    """Finish a change of a market. Every form left open shows the markets as
    they were, so none of them may save."""
    settings.new_generation(conn)
    return saving.finish(conn, url or url_for("market.index"), message)


def _count(number: int, noun: str) -> str:
    return f"{number:,} {noun}{'' if number == 1 else 's'}"


def _what(found: Recorded | None) -> str:
    if found is None:
        return "Nothing recorded"
    return (
        f"{_count(found.instruments, 'instrument')}, "
        f"{_count(found.transactions, 'transaction')}"
    )


@bp.get("/markets")
@login_required
def index() -> ResponseReturnValue:
    conn = get_db()
    listed = markets.list_markets(conn)
    recorded = markets.recorded(conn)
    moved, way = request.args.get("moved"), request.args.get("way")
    # At an end of the list that button is off: the way back takes its place.
    if listed and moved == listed[0].code and way == "up":
        way = "down"
    elif listed and moved == listed[-1].code and way == "down":
        way = "up"
    return render_template(
        "markets.html",
        moved=moved,
        way=way,
        markets=listed,
        what={m.code: _what(recorded.get(m.code)) for m in listed},
        base=rules.BASE_MARKET,
        submission_id=lambda: secrets.token_urlsafe(16),  # one for each form
    )


def _form_page(
    form: Mapping[str, str],
    errors: Mapping[str, str],
    editing: Market | None = None,
) -> str:
    conn = get_db()
    return render_template(
        "market_form.html",
        form=form,
        errors=errors,
        editing=editing,
        version=_version(editing) if editing else None,
        fixed=rules.why_currency_fixed(conn, editing) if editing else None,
        common=COMMON,
        max_name=rules.MAX_NAME,
        max_symbol=rules.MAX_SYMBOL,
        submission_id=secrets.token_urlsafe(16),
    )


def _checked(
    conn: sqlite3.Connection, editing: Market | None
) -> tuple[tuple[str, str, str], dict[str, str]]:
    return rules.check(
        conn,
        request.form.get("name", ""),
        request.form.get("currency", ""),
        request.form.get("symbol", ""),
        editing,
    )


@bp.get("/markets/new")
@login_required
def new() -> ResponseReturnValue:
    return _form_page({}, {})


@bp.post("/markets/new")
@login_required
def create() -> ResponseReturnValue:
    if saving.submission_id() is None:
        return _form_page(request.form, {"form": UNSENDABLE}), 400
    conn = get_db()
    # Nothing else may write between the check and the save.
    conn.execute("BEGIN IMMEDIATE")
    if answer := saving.repeated(conn):
        return answer
    (name, currency, symbol), errors = _checked(conn, None)
    if errors:
        conn.rollback()
        return _form_page(request.form, errors)
    markets.create(conn, currency=currency, symbol=symbol, label=name)
    return _changed(conn, f"{name} added.")


@bp.get("/markets/<code>/edit")
@login_required
def edit(code: str) -> ResponseReturnValue:
    market = _found(get_db(), code)
    form = {
        "name": market.label,
        "currency": market.currency,
        "symbol": market.symbol,
    }
    return _form_page(form, {}, market)


@bp.post("/markets/<code>/edit")
@login_required
def save(code: str) -> ResponseReturnValue:
    conn = get_db()
    conn.execute("BEGIN IMMEDIATE")
    if answer := saving.repeated(conn):
        return answer
    market = markets.get(conn, code)
    if market is None or request.form.get("version") != _version(market):
        conn.rollback()
        return _refused(CHANGED)
    if saving.submission_id() is None:
        conn.rollback()
        return _form_page(request.form, {"form": UNSENDABLE}, market), 400
    (name, currency, symbol), errors = _checked(conn, market)
    if errors:
        conn.rollback()
        return _form_page(request.form, errors, market)
    if currency != market.currency:
        # As for a removal: a change taken back now could bring back something
        # in a currency no market has.
        conn.execute("DELETE FROM undo_entries")
    markets.update(conn, code, currency=currency, symbol=symbol, label=name)
    return _changed(conn, "Market saved.")


def _remove_page(market: Market, refused: str | None) -> str:
    return render_template(
        "market_remove.html",
        market=market,
        refused=refused,
        submission_id=secrets.token_urlsafe(16),
    )


@bp.get("/markets/<code>/remove")
@login_required
def confirm_remove(code: str) -> ResponseReturnValue:
    conn = get_db()
    market = _found(conn, code)
    return _remove_page(market, rules.why_not_remove(conn, market))


def _act(code: str) -> tuple[sqlite3.Connection, Market] | Response:
    """What every button on a market starts with: the transaction, the one-time
    id, and the market as it is now."""
    if saving.submission_id() is None:
        return _refused(UNSENDABLE)
    conn = get_db()
    conn.execute("BEGIN IMMEDIATE")
    if answer := saving.repeated(conn):
        return answer
    market = markets.get(conn, code)
    if market is None:
        conn.rollback()
        return _refused(CHANGED)
    return conn, market


@bp.post("/markets/<code>/remove")
@login_required
def remove(code: str) -> ResponseReturnValue:
    started = _act(code)
    if isinstance(started, Response):
        return started
    conn, market = started
    if refused := rules.why_not_remove(conn, market):
        conn.rollback()
        return _remove_page(market, refused)
    markets.delete(conn, code)
    # An earlier change taken back now could bring back something in the
    # currency that has just gone.
    conn.execute("DELETE FROM undo_entries")
    return _changed(conn, f"{market.label} removed.")


@bp.post("/markets/<code>/hide")
@login_required
def hide(code: str) -> ResponseReturnValue:
    started = _act(code)
    if isinstance(started, Response):
        return started
    conn, market = started
    if refused := rules.why_not_hide(conn, market, today()):
        conn.rollback()
        return _refused(refused)
    markets.set_hidden(conn, code, True)
    return _changed(conn, f"{market.label} hidden.")


@bp.post("/markets/<code>/unhide")
@login_required
def unhide(code: str) -> ResponseReturnValue:
    started = _act(code)
    if isinstance(started, Response):
        return started
    conn, market = started
    markets.set_hidden(conn, code, False)
    return _changed(conn, f"{market.label} shown again.")


def _move(code: str, step: int) -> ResponseReturnValue:
    started = _act(code)
    if isinstance(started, Response):
        return started
    conn, market = started
    codes = [each.code for each in markets.list_markets(conn)]
    at = codes.index(market.code)
    to = at + step
    if 0 <= to < len(codes):
        codes[at], codes[to] = codes[to], codes[at]
        markets.reorder(conn, codes)
    # Back to the button that was pressed, which the page then focuses.
    way = "up" if step < 0 else "down"
    back = url_for("market.index", moved=code, way=way)
    return _changed(conn, "Order saved.", back)


@bp.post("/markets/<code>/up")
@login_required
def up(code: str) -> ResponseReturnValue:
    return _move(code, -1)


@bp.post("/markets/<code>/down")
@login_required
def down(code: str) -> ResponseReturnValue:
    return _move(code, 1)
