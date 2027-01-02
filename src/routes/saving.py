"""Saving a form once, and the way back from what it did.

Shared by the pages that change the ledgers. The caller has begun the
transaction that holds both the check and the write.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
from typing import Any

from flask import flash, redirect, request, session
from werkzeug.wrappers import Response

from repository import submissions, undo_entries
from routes import stale
from routes.portfolio import SUBMISSION_ID

UNDO_KEY = "undo"


def submission_id() -> str | None:
    """The one-time id of the form that was sent."""
    sent = request.form.get("submission_id", "")
    return sent if SUBMISSION_ID.fullmatch(sent) else None


def _digest() -> str:
    """Of the values sent, to tell a repeat from a changed form."""
    sent = sorted(item for item in request.form.items() if item[0] != "csrf_token")
    return hashlib.sha256(json.dumps(sent).encode()).hexdigest()


def repeated(conn: sqlite3.Connection) -> Response | None:
    """The answer to a form that has been saved already, if this one has. Every
    save asks this first, inside its transaction, so the portfolio the form was
    made for is looked at here too: raises stale.Replaced."""
    sent = submission_id()
    url = submissions.result_of(conn, sent) if sent else None
    if url is None:
        stale.check(conn)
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
        session[UNDO_KEY] = token
        flash(data["message"], "undo")
    else:
        flash("That form was already saved; nothing more was changed.")
    return redirect(url)


def finish(
    conn: sqlite3.Connection,
    url: str,
    message: str,
    undo: dict[str, Any] | None = None,
) -> Response:
    """Commit a change, together with the form's id and any way back from it."""
    sent = submission_id()
    assert sent  # noqa: S101 - every caller has refused a form without one
    token = secrets.token_urlsafe(16)
    if undo is not None:
        entry = undo | {"message": message, "submission_id": sent, "digest": _digest()}
        undo_entries.keep(conn, token, json.dumps(entry))
    submissions.record(conn, sent, url)
    conn.commit()
    if undo is None:
        flash(message)
    else:
        session[UNDO_KEY] = token
        flash(message, "undo")
    return redirect(url)
