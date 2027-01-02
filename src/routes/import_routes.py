"""The one-time import of the spreadsheet, and its reconciliation report.

Two steps, so that nothing is written by surprise: "Check this file" says what
the workbook holds, and the confirm form, sent with the same file again, writes
it. Nothing of the file is kept between the two, or written to disk here. What
it holds is untrusted: templates escape it, echoes of it are cut short, and no
part of it is logged.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import io
import re
import secrets
import sqlite3
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from decimal import Decimal
from pathlib import Path
from typing import IO

from flask import (
    Blueprint,
    Request,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    url_for,
)
from flask.typing import ResponseReturnValue
from werkzeug.exceptions import RequestEntityTooLarge

from domain.reconcile import Difference, ReconcileReport, Total, reconcile
from importer import service
from importer.archive import MAX_BYTES, NOT_XLSX, UNREADABLE
from importer.model import Adjustment, ParsedWorkbook, Problem
from importer.parser import MAX_PROBLEMS, parse_workbook
from jobs.backup import write_backup_before_import
from repository import imports, markets, submissions
from repository.markets import Market
from routes.errors import error_page
from routes.portfolio import MARKET_LABELS, SUBMISSION_ID, UNSENDABLE, today
from setup import clock
from setup.auth import login_required, require_login
from setup.config import Config
from setup.db import database_path, get_db
from setup.money import MINUS, fmt_price, fmt_units

bp = Blueprint("imports", __name__)

_UPLOAD = "imports.send"
# The rest of the form, around a file of the largest size.
_FORM_ROOM = 64 * 1024
_MAX_FILE_NAME = 100
# A problem may quote a cell, which can be as long as a cell can be.
_MAX_MESSAGE = 300
_MAX_DIFFERENCES = 50  # of each market, on the report
_MAX_CHANGES = 200  # listed of what the import changed
# What could start a new line, or hide, in the block of formulas.
_CONTROLS = re.compile("[\x00-\x1f\x7f-\x9f\u2028\u2029]+")

TOO_LARGE = "The file is larger than 10 MB."
NO_FILE = "Choose the .xlsx file first."
ANOTHER_FILE = (
    "That is not the file you checked, so nothing was imported. Choose the file "
    "again and check it."
)
ANOTHER_CHOICE = (
    "The crypto choice is not the one you checked, so nothing was imported. "
    "Choose the file again and check it."
)
HOLDS_DATA = (
    "The app already holds data, so nothing was imported. Check the file again, "
    "then tick the box to delete what is in the app and import again."
)
NO_BACKUP = "The backup could not be written, so nothing was changed."
FAILED = "The import failed and nothing was changed."

# The kinds an import counts, as they are named on the page.
_KINDS = (
    ("instruments", "Instruments"),
    ("transactions", "Transactions"),
    ("cash_entries", "Cash entries"),
    ("history", "History rows"),
    ("unlisted", "Other holdings"),
    ("retirement", "CPF and SRS balances"),
    ("rates", "Exchange rates"),
)
_FIELDS = {
    "units": "Units",
    "cost": "Cost",
    "realised": "Realised gain",
    "dividends": "Dividends collected",
}
# What differs on the first row that does.
_ROW_NOTES = {
    "units": "The running units differ there.",
    "cost": "The running cost differs there.",
    "realised": "The gain from that sale differs there.",
    "dividends": "The amount of that dividend differs there.",
}


class UploadRequest(Request):
    """Holds an uploaded file in memory.

    Werkzeug would put a large one in a temporary file. The size of a request is
    limited, so this is bounded.
    """

    def _get_file_stream(
        self,
        total_content_length: int | None,
        content_type: str | None,
        filename: str | None = None,
        content_length: int | None = None,
    ) -> IO[bytes]:
        return io.BytesIO()


def admit_upload() -> ResponseReturnValue | None:
    """before_request: let the upload be larger than other forms.

    It must run before anything reads the form, CSRF protection included, and
    so asks for the login itself: only the owner gets the larger limit.
    """
    if request.endpoint != _UPLOAD:
        return None
    if refused := require_login():
        return refused
    request.max_content_length = MAX_BYTES + _FORM_ROOM
    return None


def too_large(error: RequestEntityTooLarge) -> ResponseReturnValue:
    """A sentence on the import page; other routes get the app's error page."""
    if request.endpoint != _UPLOAD:
        return error_page(error)
    return _form_page(TOO_LARGE), 413


@dataclass(frozen=True)
class Summary:
    """What a checked workbook would bring in."""

    file_name: str
    digest: str
    counts: Sequence[tuple[str, int]]
    button: str
    as_of: dt.date
    traded: tuple[dt.date, dt.date] | None  # first and last transaction
    history: tuple[dt.date, dt.date] | None
    skipped: int
    replaced: int  # history rows a later one of the same date stands for
    changes: Sequence[Adjustment]
    more_changes: int
    leave_out_crypto: bool  # the choice, sent again to confirm
    crypto_left_out: bool | None  # None: there is no crypto to speak of


@dataclass(frozen=True)
class Figure:
    """A figure of the app's beside the sheet's, as text ready to show."""

    field: str
    sheet: str
    row: int
    money: bool
    app: str
    sheet_value: str
    difference: str
    note: str = ""


@dataclass(frozen=True)
class Differing:
    instrument_id: int
    name: str
    figures: Sequence[Figure]  # against its Stock Summary row
    parted: Figure | None  # the first transaction row that differs


@dataclass(frozen=True)
class Section:
    """One market's differences."""

    label: str
    totals: Sequence[Figure]
    instruments: Sequence[Differing]
    more: int  # differences not listed


def _number(count: int, noun: str) -> str:
    return f"{count:,} {noun}{'' if count == 1 else 's'}"


def _leaves_out_crypto(field: str) -> bool:
    """The choice a form made. Left out unless it says otherwise.

    An unticked box sends nothing, so the form sends "no" beside it.
    """
    values = request.form.getlist(field)
    return "yes" in values or "no" not in values


def _form_page(error: str | None = None, *, leave_out_crypto: bool = True) -> str:
    conn = get_db()
    return render_template(
        "import.html",
        stage="form",
        error=error,
        leave_out_crypto=leave_out_crypto,
        holds_data=not service.database_is_empty(conn),
        imported=imports.latest_run(conn) is not None,
        submission_id=secrets.token_urlsafe(16),
    )


def _problems_page(
    problems: Sequence[Problem], *, leave_out_crypto: bool = True
) -> str:
    sheets: dict[str, list[tuple[int | None, str]]] = {}
    for problem in problems[:MAX_PROBLEMS]:
        message = problem.message
        if len(message) > _MAX_MESSAGE:
            message = message[:_MAX_MESSAGE] + "…"
        heading = problem.sheet or "The file as a whole"
        sheets.setdefault(heading, []).append((problem.row, message))
    rest = problems[MAX_PROBLEMS:]
    more = None
    if len(rest) == 1 and not rest[0].sheet:
        more = rest[0].message  # the parser's own count of the others
    elif rest:
        more = f"And {_number(len(rest), 'more problem')}."
    return render_template(
        "import.html",
        stage="problems",
        sheets=sheets,
        more=more,
        leave_out_crypto=leave_out_crypto,
        imported=False,
        submission_id=secrets.token_urlsafe(16),
    )


def _span(days: Sequence[dt.date]) -> tuple[dt.date, dt.date] | None:
    return (min(days), max(days)) if days else None


def _confirm_page(
    parsed: ParsedWorkbook, file_name: str, digest: str, leave_out_crypto: bool
) -> str:
    counts = parsed.counts
    summary = Summary(
        file_name=file_name,
        digest=digest,
        counts=[(label, counts[key]) for key, label in _KINDS],
        button=(
            f"Import {_number(counts['transactions'], 'transaction')} and "
            f"{_number(counts['history'], 'history row')}"
        ),
        as_of=parsed.as_of,
        traded=_span([txn.date for txn in parsed.transactions]),
        history=_span([row.date for row in parsed.history]),
        skipped=sum(parsed.skipped_rows.values()),
        replaced=parsed.history_duplicates,
        changes=parsed.adjustments[:_MAX_CHANGES],
        more_changes=len(parsed.adjustments[_MAX_CHANGES:]),
        leave_out_crypto=leave_out_crypto,
        crypto_left_out=parsed.crypto_left_out,
    )
    return render_template(
        "import.html",
        stage="confirm",
        summary=summary,
        holds_data=not service.database_is_empty(get_db()),
        submission_id=secrets.token_urlsafe(16),
    )


def _parse(
    data: bytes, leave_out_crypto: bool
) -> tuple[ParsedWorkbook | None, list[Problem]]:
    try:
        return parse_workbook(data, today(), leave_out_crypto=leave_out_crypto)
    except Exception as error:
        # The kind alone: the message or a traceback could quote the file.
        current_app.logger.error("Reading a workbook failed: %s", type(error).__name__)
        return None, [Problem("", None, UNREADABLE)]


class _NoBackup(Exception):
    pass


def _back_up(now: dt.datetime) -> Path:
    database = database_path()
    try:
        return write_backup_before_import(database, database.parent / "backups", now)
    except (OSError, sqlite3.Error) as error:
        raise _NoBackup from error


def _already_saved(url: str) -> ResponseReturnValue:
    flash("That form was already saved; nothing more was changed.")
    return redirect(url)


def _import(
    conn: sqlite3.Connection,
    parsed: ParsedWorkbook,
    file_name: str,
    sent: str,
    wipe: bool,
    leave_out: bool,
) -> ResponseReturnValue:
    """Write the workbook, deleting what was there if asked, in one transaction."""
    config: Config = current_app.extensions["portfolio_config"]
    now = clock.utc_now().astimezone(config.timezone)
    url = url_for("imports.report")
    backup: Path | None = None
    try:
        # Held from here, so that the backup is of exactly what is deleted and a
        # second sending of this form waits, then finds itself recorded.
        conn.execute("BEGIN IMMEDIATE")
        if first := submissions.result_of(conn, sent):
            conn.rollback()
            return _already_saved(first)
        if wipe and not service.database_is_empty(conn):
            backup = _back_up(now)
            service.wipe(conn)
        service.run_import(conn, parsed, file_name, now, commit=False)
        submissions.record(conn, sent, url)
        conn.commit()
    except service.DatabaseNotEmpty:
        conn.rollback()
        return _form_page(HOLDS_DATA, leave_out_crypto=leave_out)
    except service.ImportRejected as error:
        conn.rollback()
        return _problems_page(error.problems, leave_out_crypto=leave_out)
    except _NoBackup as error:
        conn.rollback()
        current_app.logger.error(
            "The backup before an import failed: %s",
            type(error.__cause__).__name__,
        )
        return _form_page(NO_BACKUP, leave_out_crypto=leave_out)
    except Exception as error:
        conn.rollback()
        current_app.logger.error("The import failed: %s", type(error).__name__)
        return _form_page(FAILED, leave_out_crypto=leave_out)
    flash("Spreadsheet imported.")
    if backup:
        flash(
            f"What was there before is saved as backups/{backup.name} in the "
            "data folder."
        )
    return redirect(url)


@bp.get("/import")
@login_required
def show() -> ResponseReturnValue:
    return _form_page()


@bp.post("/import")
@login_required
def send() -> ResponseReturnValue:
    sent = request.form.get("submission_id", "")
    if not SUBMISSION_ID.fullmatch(sent):
        return _form_page(UNSENDABLE), 400
    conn = get_db()
    confirming = request.form.get("step") == "confirm"
    if confirming and (first := submissions.result_of(conn, sent)):
        return _already_saved(first)
    wipe = bool(request.form.get("wipe"))
    leave_out = _leaves_out_crypto("leave_out_crypto")
    # Checking writes nothing, so only the confirm step needs the box.
    if confirming and not wipe and not service.database_is_empty(conn):
        return _form_page(HOLDS_DATA, leave_out_crypto=leave_out)

    upload = request.files.get("workbook")
    if upload is None or not upload.filename:
        return _form_page(NO_FILE, leave_out_crypto=leave_out)
    data = upload.stream.read(MAX_BYTES + 1)
    digest = hashlib.sha256(data).hexdigest()
    if confirming and request.form.get("digest") != digest:
        return _form_page(ANOTHER_FILE, leave_out_crypto=leave_out)
    if confirming and _leaves_out_crypto("checked_leave_out_crypto") != leave_out:
        return _form_page(ANOTHER_CHOICE, leave_out_crypto=leave_out)
    if not upload.filename.casefold().endswith(".xlsx"):
        return _problems_page([Problem("", None, NOT_XLSX)], leave_out_crypto=leave_out)
    parsed, problems = _parse(data, leave_out)
    if parsed is None:
        return _problems_page(problems, leave_out_crypto=leave_out)
    file_name = re.split(r"[/\\]", upload.filename)[-1][:_MAX_FILE_NAME]
    if not confirming:
        return _confirm_page(parsed, file_name, digest, leave_out)
    return _import(conn, parsed, file_name, sent, wipe, leave_out)


# --- the report ---------------------------------------------------------------


def _signed(amount: Decimal, text: str) -> str:
    sign = MINUS if amount < 0 else "+" if amount > 0 else ""
    return sign + text


def _figure(
    field: str,
    symbol: str,
    app: Decimal,
    sheet_value: Decimal,
    sheet: str = "",
    row: int = 0,
) -> Figure:
    money = field != "units"
    difference = app - sheet_value

    def shown(amount: Decimal) -> str:
        if not money:
            return fmt_units(amount)
        # To four places: two could show figures that differ as the same.
        size = f"{symbol} {fmt_price(abs(amount))}"
        return MINUS + size if amount < 0 else size

    return Figure(
        _FIELDS[field],
        sheet,
        row,
        money,
        shown(app),
        shown(sheet_value),
        _signed(difference, shown(abs(difference))),
    )


def _compared(item: Difference, symbol: str) -> Figure:
    figure = _figure(
        item.field, symbol, item.app, item.sheet_value, item.sheet, item.row
    )
    if item.scope == "transaction":
        return replace(figure, note=_ROW_NOTES[item.field])
    return figure


def _total(total: Total, symbol: str) -> Figure:
    figure = _figure(total.field, symbol, total.app, total.sheet_value)
    if not total.left_out:
        return figure
    return replace(
        figure,
        note=f"Without {_number(total.left_out, 'instrument')} the spreadsheet "
        "gave no figure for.",
    )


def _explained_totals(
    found: ReconcileReport, listed: Sequence[Market]
) -> list[tuple[str, Figure]]:
    """The totals that differ only because of what was changed on import."""
    return [
        (MARKET_LABELS.get(market.code, market.code), _total(total, market.symbol))
        for market in listed
        for total in found.totals
        if total.market == market.code and total.explained
    ]


def _changed(found: ReconcileReport, symbols: Mapping[str, str]) -> list[Differing]:
    """The instruments with an adjusted row, and how they differ because of it."""
    listed = []
    room = _MAX_DIFFERENCES
    for key, changed in sorted(
        found.changed.items(), key=lambda item: (item[1].name.casefold(), item[0])
    ):
        figures = [
            _compared(item, symbols[item.market]) for item in changed.differences[:room]
        ]
        room -= len(figures)
        parted = None
        if room and changed.parted:
            parted = _compared(changed.parted, symbols[changed.parted.market])
            room -= 1
        listed.append(Differing(key, changed.name, figures, parted))
    return listed


def _differing(market: Market, found: ReconcileReport) -> Section | None:
    def figure(item: Difference) -> Figure:
        return _compared(item, market.symbol)

    wrong: dict[int, list[Difference]] = {}
    for item in found.differences:
        if item.market == market.code:
            wrong.setdefault(item.instrument_id, []).append(item)
    parted = {
        key: item
        for key, item in found.first_divergence.items()
        if item.market == market.code
    }
    names = {key: item.name for key, item in parted.items()}
    names |= {key: items[0].name for key, items in wrong.items()}
    totals = [
        _total(total, market.symbol)
        for total in found.differing_totals
        if total.market == market.code
    ]
    if not names and not totals:
        return None

    listed: list[Differing] = []
    room = _MAX_DIFFERENCES
    for key in sorted(names, key=lambda key: (names[key].casefold(), key)):
        if not room:
            break
        figures = [figure(item) for item in wrong.get(key, [])[:room]]
        room -= len(figures)
        first = None
        if room and key in parted:
            first = figure(parted[key])
            room -= 1
        listed.append(Differing(key, names[key], figures, first))
    total = sum(len(items) for items in wrong.values()) + len(parted)
    return Section(
        MARKET_LABELS.get(market.code, market.code),
        totals,
        listed,
        total - (_MAX_DIFFERENCES - room),
    )


def _opening(found: ReconcileReport) -> str:
    if not found.compared:
        return "The spreadsheet gave no figures to compare with."
    if found.matches:
        changed = found.explained or any(total.explained for total in found.totals)
        apart = " apart from what was changed on import" if changed else ""
        return (
            f"Everything matches the spreadsheet{apart}: "
            f"{_number(found.instruments_compared, 'instrument')} and "
            f"{_number(found.rows_compared, 'transaction row')} compared."
        )
    # A total can differ by itself: many figures each a fraction of a cent off.
    wrong, noun = found.unexplained, "figure"
    if not wrong:
        wrong, noun = len(found.differing_totals), "market total"
    verb = "differs" if wrong == 1 else "differ"
    return f"{_number(wrong, noun)} {verb} from the spreadsheet."


def _not_compared(count: int) -> str | None:
    if not count:
        return None
    them = "it" if count == 1 else "them"
    return (
        f"{_number(count, 'instrument')} could not be compared because the "
        f"spreadsheet shows no figures for {them}."
    )


@bp.get("/import/report")
@login_required
def report() -> ResponseReturnValue:
    conn = get_db()
    run = imports.latest_run(conn)
    if run is None:
        return render_template("import_report.html", run=None)
    found = reconcile(conn, run.id)
    listed = markets.list_markets(conn)
    sections = [section for market in listed if (section := _differing(market, found))]
    changed = _changed(found, {market.code: market.symbol for market in listed})
    changes = run.adjustments[:_MAX_CHANGES]
    return render_template(
        "import_report.html",
        run=run,
        opening=_opening(found),
        sections=sections,
        changed=changed,
        changed_totals=_explained_totals(found, listed),
        not_compared=_not_compared(found.instruments_not_compared),
        changes=changes,
        more_changes=len(run.adjustments) - len(changes),
        not_available=found.not_available,
        counts=[(label, run.counts.get(key, 0)) for key, label in _KINDS],
        skipped=run.counts.get("skipped_rows", {}),
        replaced=run.counts.get("history_duplicates", 0),
        crypto_left_out=run.counts.get("crypto_left_out"),
        formulas="\n".join(
            f"{item.sheet} {item.cell}: {_CONTROLS.sub(' ', item.formula)}"
            for item in run.formulas
        ),
    )
