"""Restoring from an export: everything in the app is replaced by what it holds.

Two steps, as for the import. "Check this file" says what the export holds
beside what the app holds now, and the confirm form, sent with the same file
again, takes a backup and replaces it. Nothing of the file is kept between the
two, or written to disk. What it holds is untrusted and none of it is logged.

The confirm form carries the app's signature of the checked file's digest, of
that form's own one-time id, of the login it was made in and of the time, so the
check step cannot be left out, and what it allows runs out after an hour.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import re
import secrets
import sqlite3
from collections.abc import Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass

from flask import (
    Blueprint,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from flask.typing import ResponseReturnValue

from domain import refresh
from export import dump
from export import service as export_service
from jobs.backup import write_backup_before
from repository import submissions
from restore import reader, service
from routes import stale, uploads
from routes.portfolio import SUBMISSION_ID, UNSENDABLE
from setup import clock
from setup.auth import login_required, session_id
from setup.config import Config
from setup.db import database_path, get_db, migration_names

bp = Blueprint("restore", __name__)

_MAX_FILE_NAME = 100
_RETRY_AFTER_SECONDS = 5

NO_FILE = "Choose the .zip file first."
ANOTHER_FILE = (
    "That is not the file you checked, so nothing was restored. Choose the file "
    "again and check it."
)
OLD_CHECK = (
    "That check is more than an hour old, so nothing was restored. Check the file "
    "again."
)
_CHECK_SECONDS = 60 * 60
NOT_TICKED = (
    "Nothing was restored. Check the file again, then tick the box to delete "
    "what is in the app and restore."
)
BUSY = "Another export or restore is still running. Try again in a moment."
REFRESHING = "Prices are being refreshed. Wait a minute, then try again."
NO_BACKUP = "The backup could not be written, so nothing was changed."
FAILED = "The restore failed and nothing was changed."
DONE = "Export restored. Every row was compared with the file and matches."
DONE_UPGRADED = (
    "Export restored. The file was made by an earlier version of the app, so its "
    "rows were brought up to date first; every row was then compared and matches."
)

# As each table is named on the page.
_LABELS = {
    "markets": "Markets",
    "instruments": "Instruments",
    "transactions": "Transactions",
    "cash_entries": "Cash entries",
    "manual_holdings": "Other holdings",
    "retirement_balances": "CPF and SRS balances",
    "snapshots": "History rows",
    "snapshot_skips": "Skipped days",
    "prices": "Prices",
    "fx_rates": "Exchange rates",
    "import_runs": "Spreadsheet imports",
    "import_sheet_figures": "Figures kept from the spreadsheet",
}


@dataclass(frozen=True)
class Checked:
    """What a checked export holds, beside what the app does."""

    file_name: str
    digest: str
    exported_at: dt.datetime
    counts: Sequence[tuple[str, int, int]]  # label, in the file, in the app
    button: str


def _number(count: int, one: str, many: str) -> str:
    return f"{count:,} {one if count == 1 else many}"


def _demo() -> bool:
    config: Config = current_app.extensions["portfolio_config"]
    return config.demo


def _page(error: str | None = None) -> str:
    return render_template(
        "restore.html",
        stage="demo" if _demo() else "form",
        error=error,
        submission_id=secrets.token_urlsafe(16),
    )


uploads.accept("restore.send", reader.MAX_BYTES, lambda: _page(reader.TOO_LARGE))


def checked_token(
    secret: str, submission_id: str, digest: str, session: str, issued: int
) -> str:
    """The app's word that the file of ``digest`` was checked at ``issued``, in
    seconds since 1970."""
    said = f"restore:{submission_id}:{digest}:{session}:{issued}".encode()
    return f"{issued}.{hmac.new(secret.encode(), said, 'sha256').hexdigest()}"


def _now() -> int:
    return int(clock.utc_now().timestamp())


def _token(submission_id: str, digest: str, issued: int) -> str:
    config: Config = current_app.extensions["portfolio_config"]
    return checked_token(config.secret_key, submission_id, digest, session_id(), issued)


def _refusal(sent: str, digest: str, checked: str) -> str | None:
    """Why the confirm form does not allow the file of ``digest``, if it does not."""
    stamp = checked.partition(".")[0]
    whole = stamp.isascii() and stamp.isdigit() and len(stamp) <= 12
    issued = int(stamp) if whole else 0
    wanted = _token(sent, digest, issued)
    if not hmac.compare_digest(checked.encode(), wanted.encode()):
        return ANOTHER_FILE
    return OLD_CHECK if _now() - issued > _CHECK_SECONDS else None


def _confirm_page(
    conn: sqlite3.Connection,
    file: reader.RestoreFile,
    prepared: sqlite3.Connection,
    file_name: str,
    digest: str,
) -> str:
    held: Mapping[str, int] = {
        # The names are the fixed ones of RESTORE_TABLES.
        table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]  # noqa: S608
        for table in dump.RESTORE_TABLES
    }
    found = {name: len(table.rows) for name, table in dump.tables(prepared).items()}
    checked = Checked(
        file_name=file_name,
        digest=digest,
        exported_at=file.exported_at,
        counts=[
            (_LABELS[table], found.get(table, 0), held[table])
            for table in dump.RESTORE_TABLES
        ],
        button=(
            f"Restore "
            f"{_number(found['transactions'], 'transaction', 'transactions')} and "
            f"{_number(found['snapshots'], 'history row', 'history rows')}"
        ),
    )
    once = secrets.token_urlsafe(16)
    return render_template(
        "restore.html",
        stage="confirm",
        checked=checked,
        token=_token(once, digest, _now()),
        submission_id=once,
    )


def _already_saved() -> ResponseReturnValue:
    flash("That form was already saved; nothing more was changed.")
    return redirect(url_for("summary.summary"))


class _NoBackup(Exception):
    pass


def _replace(
    conn: sqlite3.Connection, prepared: sqlite3.Connection, sent: str, done: str
) -> ResponseReturnValue:
    """Back up, then replace everything, in one transaction."""
    config: Config = current_app.extensions["portfolio_config"]
    now = clock.utc_now().astimezone(config.timezone)
    database = database_path()
    try:
        # Held from here, so that the backup is of exactly what is deleted and a
        # second sending of this form waits, then finds itself recorded.
        conn.execute("BEGIN IMMEDIATE")
        if submissions.result_of(conn, sent):
            conn.rollback()
            return _already_saved()
        stale.check(conn)
        try:
            backup = write_backup_before(
                "restore", database, database.parent / "backups", now
            )
        except (OSError, sqlite3.Error) as error:
            raise _NoBackup from error
        service.restore(conn, prepared, commit=False)
        submissions.record(conn, sent, url_for("summary.summary"))
        conn.commit()
    except stale.Replaced:
        raise
    except _NoBackup as error:
        conn.rollback()
        current_app.logger.error(
            "The backup before a restore failed: %s", type(error.__cause__).__name__
        )
        return _page(NO_BACKUP)
    except Exception as error:
        conn.rollback()
        # The kind alone: the message could quote the file.
        current_app.logger.error("The restore failed: %s", type(error).__name__)
        return _page(FAILED)
    # What it would take back is gone.
    session.pop("undo", None)
    flash(done)
    flash(
        f"What was there before is saved as backups/{backup.name} in the data folder."
    )
    return redirect(url_for("summary.summary"))


def _check_or_restore(
    conn: sqlite3.Connection,
    data: bytes,
    file_name: str,
    digest: str,
    sent: str,
    confirming: bool,
) -> ResponseReturnValue:
    try:
        file = reader.read(data)
        prepared = service.prepare(file)
    except reader.Refused as refused:
        return _page(str(refused))
    except Exception as error:
        current_app.logger.error("Reading an export failed: %s", type(error).__name__)
        return _page(reader.DAMAGED)
    with closing(prepared):
        if not confirming:
            return _confirm_page(conn, file, prepared, file_name, digest)
        try:
            with refresh.paused():
                current = set(file.migrations) == set(migration_names())
                return _replace(
                    conn, prepared, sent, DONE if current else DONE_UPGRADED
                )
        except refresh.RefreshRunning:
            return _page(REFRESHING)


@bp.get("/export/restore")
@login_required
def show() -> ResponseReturnValue:
    return _page()


@bp.post("/export/restore")
@login_required
def send() -> ResponseReturnValue:
    if _demo():
        return _page(), 403
    sent = request.form.get("submission_id", "")
    if not SUBMISSION_ID.fullmatch(sent):
        return _page(UNSENDABLE), 400
    conn = get_db()
    confirming = request.form.get("step") == "confirm"
    if confirming and submissions.result_of(conn, sent):
        return _already_saved()
    # Checking writes nothing, so only the confirm step needs the box.
    if confirming and request.form.get("replace") != "yes":
        return _page(NOT_TICKED)
    upload = request.files.get("export")
    if upload is None or not upload.filename:
        return _page(NO_FILE)
    data = upload.stream.read(reader.MAX_BYTES + 1)
    digest = hashlib.sha256(data).hexdigest()
    checked = request.form.get("checked", "")
    if confirming and (refusal := _refusal(sent, digest, checked)):
        return _page(refusal)
    file_name = re.split(r"[/\\]", upload.filename)[-1][:_MAX_FILE_NAME]
    try:
        # Reading one takes memory, as writing one does.
        with export_service.exclusive():
            return _check_or_restore(conn, data, file_name, digest, sent, confirming)
    except export_service.Busy:
        return _page(BUSY), 503, {"Retry-After": str(_RETRY_AFTER_SECONDS)}
