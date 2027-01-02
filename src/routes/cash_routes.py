"""The cash ledger: every entry with its running total, adding, and changing."""

from __future__ import annotations

import secrets
import sqlite3
from collections.abc import Mapping
from dataclasses import replace

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask.typing import ResponseReturnValue
from werkzeug.wrappers import Response

from domain.cash import FLOWS, CashEntry, with_running
from repository import cash_entries, instruments
from routes import cash_form, saving
from routes.portfolio import UNSENDABLE, plain, today
from setup.auth import login_required
from setup.db import get_db

bp = Blueprint("cash", __name__)

PAGE_SIZE = 50
_LARGEST_ID = 2**63 - 1


def _page_number() -> int:
    text = request.args.get("page", "")
    if not (text.isascii() and text.isdigit() and len(text) <= 9):
        return 1
    return max(int(text), 1)


@bp.get("/cash")
@login_required
def index() -> ResponseReturnValue:
    conn = get_db()
    pages = max((cash_entries.count(conn) + PAGE_SIZE - 1) // PAGE_SIZE, 1)
    page = min(_page_number(), pages)
    newest_first = cash_entries.page(conn, PAGE_SIZE, (page - 1) * PAGE_SIZE)
    rows: list[tuple[CashEntry, object]] = []
    if newest_first:
        oldest = newest_first[-1]
        assert oldest.id  # noqa: S101 - it was read from the database
        opening = cash_entries.balance_before(conn, oldest.date, oldest.id)
        rows = [*reversed(with_running(newest_first[::-1], opening))]
    return render_template(
        "cash.html",
        rows=rows,
        balance=cash_entries.balance(conn),
        label=cash_form.label,
        page=page,
        pages=pages,
    )


def _entry_or_404(conn: sqlite3.Connection, entry_id: int) -> CashEntry:
    found = cash_entries.get(conn, entry_id) if entry_id <= _LARGEST_ID else None
    if found is None:
        abort(404)
    return found


def _form_page(
    form: Mapping[str, str],
    errors: Mapping[str, str],
    editing: CashEntry | None = None,
    *,
    deleting: bool = False,
) -> str:
    # Said only while the field holds what it would be true of.
    held = cash_form.held_as(editing) if editing else None
    if held and form.get("amount") != plain(held[1]):
        held = None
    return render_template(
        "cash_form.html",
        held=held,
        form=form,
        errors=errors,
        editing=editing,
        deleting=deleting,
        version=cash_form.version(editing) if editing else None,
        submission_id=secrets.token_urlsafe(16),
        latest_date=today().isoformat(),
        directions=cash_form.DIRECTIONS,
        flows=FLOWS,
        labels=cash_form.LABELS,
        label=cash_form.label,
        names=[item.name for item in instruments.search(get_db(), "", limit=-1)],
        max_name=cash_form.MAX_ASSET,
        max_remarks=cash_form.MAX_CASH_REMARKS,
    )


def _refuse_stale() -> Response:
    flash(
        "This entry was changed or removed since you opened this page. "
        "Open it again from the list.",
        "error",
    )
    return redirect(url_for("cash.index"))


@bp.get("/cash/new")
@login_required
def new() -> ResponseReturnValue:
    return _form_page({"date": today().isoformat(), "flow": "Inflow"}, {})


@bp.post("/cash/new")
@login_required
def create() -> ResponseReturnValue:
    if saving.submission_id() is None:
        return _form_page(request.form, {"form": UNSENDABLE}), 400
    conn = get_db()
    # Nothing else may write between the check and the save.
    conn.execute("BEGIN IMMEDIATE")
    if answer := saving.repeated(conn):
        return answer
    entry, errors = cash_form.evaluate(request.form)
    if entry is None:
        conn.rollback()
        return _form_page(request.form, errors)
    cash_entries.add(conn, entry)
    return saving.finish(conn, url_for("cash.index"), "Entry saved.")


@bp.get("/cash/<int:entry_id>/edit")
@login_required
def edit(entry_id: int) -> ResponseReturnValue:
    entry = _entry_or_404(get_db(), entry_id)
    return _form_page(cash_form.stored_form(entry), {}, entry)


@bp.get("/cash/<int:entry_id>/delete")
@login_required
def confirm_delete(entry_id: int) -> ResponseReturnValue:
    entry = _entry_or_404(get_db(), entry_id)
    return _form_page({}, {}, entry, deleting=True)


def _change(entry_id: int, *, deleting: bool) -> ResponseReturnValue:
    """Save or delete an entry that stands on its own."""
    conn = get_db()
    conn.execute("BEGIN IMMEDIATE")
    if answer := saving.repeated(conn):
        return answer
    row = cash_entries.get(conn, entry_id) if entry_id <= _LARGEST_ID else None
    if row and row.transaction_id is not None:
        conn.rollback()
        abort(404)  # it is changed through its trade
    if saving.submission_id() is None:
        conn.rollback()
        if row is None:
            return _refuse_stale()
        form = {} if deleting else cash_form.stored_form(row)
        return _form_page(form, {"form": UNSENDABLE}, row, deleting=deleting), 400
    if row is None or request.form.get("version") != cash_form.version(row):
        conn.rollback()
        return _refuse_stale()
    if deleting:
        cash_entries.delete(conn, entry_id)
        undo = {"action": cash_form.DELETED, "entry": cash_form.snapshot(row)}
        return saving.finish(conn, url_for("cash.index"), "Entry deleted.", undo)
    entry, errors = cash_form.evaluate(request.form)
    if entry is None:
        conn.rollback()
        return _form_page(request.form, errors, row)
    cash_entries.update(
        conn, replace(entry, id=row.id, conversion_ratio=row.conversion_ratio)
    )
    return saving.finish(conn, url_for("cash.index"), "Entry updated.")


@bp.post("/cash/<int:entry_id>/edit")
@login_required
def save(entry_id: int) -> ResponseReturnValue:
    return _change(entry_id, deleting=False)


@bp.post("/cash/<int:entry_id>/delete")
@login_required
def delete(entry_id: int) -> ResponseReturnValue:
    return _change(entry_id, deleting=True)
