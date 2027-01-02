"""Forms made for a portfolio that has since been replaced.

A restore, and an import that deletes first, give ids out again, so a page left
open from before names other records than it shows. A change of a market makes
its prices and amounts mean something else. Every form says which portfolio it
was made for, and one made for another saves nothing.

Looked at before any request is handled, and again by whatever saves, once it
holds the write lock: a replacement may have ended while it waited for it.
"""

from __future__ import annotations

import sqlite3

from flask import g, render_template, request
from flask.typing import ResponseReturnValue
from markupsafe import Markup

from repository import settings, submissions
from setup.auth import PUBLIC_ENDPOINTS
from setup.db import get_db

FIELD = "generation"
HEADING = "Nothing was saved"
REPLACED = (
    "The portfolio or its markets changed since this page was opened. Nothing "
    "was saved; open the page again."
)
# These post, and save nothing of the portfolio: the downloads, logging out, and
# the sums the transaction form asks for as it is typed in.
_EXEMPT = PUBLIC_ENDPOINTS | {
    "auth.logout",
    "export.workbook",
    "export.csv_files",
    "transaction.preview",
}


def field() -> Markup:
    """The hidden field of every form that saves, for the templates."""
    # Not read yet where a page is drawn before the hook below has run, as for
    # an upload that is too large.
    if FIELD not in g:
        g.generation = settings.generation(get_db())
    return Markup('<input type="hidden" name="{}" value="{}">').format(
        FIELD, g.generation
    )


class Replaced(Exception):
    """The form that was sent is of a portfolio that has been replaced."""


def refusal(_error: Replaced | None = None) -> ResponseReturnValue:
    page = render_template("error.html", heading=HEADING, sentence=REPLACED)
    return page, 409


def replaced(conn: sqlite3.Connection) -> bool:
    """Whether the form that was sent is of another portfolio than this one. One
    with no such field is of the portfolio that was never replaced."""
    return request.form.get(FIELD, "") != settings.generation(conn)


def check(conn: sqlite3.Connection) -> None:
    """For whatever is about to write, inside its transaction, once it has seen
    that the form was not saved already: roll it back and raise Replaced if the
    form is of another portfolio."""
    if replaced(conn):
        conn.rollback()
        raise Replaced


def refuse_stale_form() -> ResponseReturnValue | None:
    """before_request hook, after the login's."""
    # What needs no login saves nothing, and must answer without the database.
    if request.endpoint in PUBLIC_ENDPOINTS:
        return None
    # Read before the page's own figures, so that a page is never marked newer
    # than what it shows.
    g.generation = settings.generation(get_db())
    if request.method != "POST" or request.endpoint in _EXEMPT:
        return None
    # One sent again after it was saved, as the restore's own confirm form may
    # be, is answered as that: its route saves nothing of it.
    sent = request.form.get("submission_id", "")
    if sent and submissions.result_of(get_db(), sent):
        return None
    return refusal() if replaced(get_db()) else None
