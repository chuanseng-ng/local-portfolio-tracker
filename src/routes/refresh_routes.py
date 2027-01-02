"""The "Refresh prices" button: one fetch of every price, said in a sentence."""

from __future__ import annotations

import sqlite3

from flask import Blueprint, current_app, flash, redirect, request
from flask.typing import ResponseReturnValue

from domain import refresh as refreshing
from domain.refresh import RefreshResult, RefreshRunning, RefreshTooSoon
from feed.base import Feed
from repository import feed_state, submissions
from routes.portfolio import SUBMISSION_ID, UNSENDABLE, today
from setup import clock
from setup.auth import login_required, safe_next_url
from setup.db import get_db

bp = Blueprint("refresh", __name__)

# This many of the names that failed are listed; the rest are counted.
_NAMED = 5


def _too_soon(seconds: int) -> str:
    unit = "second" if seconds == 1 else "seconds"
    return (
        f"Prices were refreshed less than a minute ago. Try again in {seconds} {unit}."
    )


def _say(result: RefreshResult) -> None:
    if result.unavailable:
        flash(
            "The price feed could not be reached. Your prices are unchanged.", "error"
        )
        return
    asked = result.updated or result.failed or result.older
    if asked:
        unit = "price" if result.updated == 1 else "prices"
        sentence = f"{result.updated} {unit} updated."
    elif result.rates_updated:
        unit = "rate" if result.rates_updated == 1 else "rates"
        sentence = f"{result.rates_updated} exchange {unit} updated."
    elif result.rates_failed:
        sentence = ""
    elif result.past_rates is not None:
        unit = "rate" if result.past_rates == 1 else "rates"
        sentence = f"{result.past_rates} past exchange {unit} added."
    else:
        flash("No holdings have a ticker, so there is nothing to refresh.")
        return
    if result.failed:
        names = ", ".join(result.failed[:_NAMED])
        if len(result.failed) > _NAMED:
            names += f" and {len(result.failed) - _NAMED} more"
        sentence += f" {len(result.failed)} could not be fetched: {names}."
    if result.rates_failed:
        count = len(result.rates_failed)
        unit = "rate" if count == 1 else "rates"
        pairs = ", ".join(result.rates_failed)
        sentence += f" {count} exchange {unit} could not be fetched: {pairs}."
    flash(sentence.strip())


def _claim(conn: sqlite3.Connection, sent: str, back: str) -> bool:
    """Take the form's id before fetching; False if it has been taken."""
    try:
        submissions.record(conn, sent, back)
        conn.commit()
    except sqlite3.IntegrityError:
        conn.rollback()
        return False
    return True


def _say_how_it_stands(conn: sqlite3.Connection) -> None:
    """For a form sent again, as by a double tap, whose answer may be lost."""
    if refreshing.is_running():
        flash("A refresh is already running.")
    elif wait := refreshing.seconds_until_next_manual(conn, clock.utc_now()):
        flash(_too_soon(wait))
    else:
        flash("This page was already submitted. Press Refresh prices again.")


def _broke_down(conn: sqlite3.Connection, before: tuple[int, int] | None) -> str:
    """What to say of a run that raised, by what it had stored before it did."""
    run = feed_state.latest_run(conn, "manual")
    count = run[1] if run and run != before else 0
    if not count:
        return "The refresh failed. Your prices are unchanged."
    prices = "price was" if count == 1 else "prices were"
    return f"The refresh stopped part-way. {count} {prices} updated before it stopped."


def _refresh(conn: sqlite3.Connection) -> None:
    feed: Feed | None = current_app.extensions["feed"]
    if feed is None:
        flash("The price feed is switched off.")
        return
    before = feed_state.latest_run(conn, "manual")
    try:
        result = refreshing.refresh_prices(conn, feed, today(), "manual")
    except RefreshRunning:
        flash("A refresh is already running.")
    except RefreshTooSoon as error:
        flash(_too_soon(error.seconds))
    # Whatever went wrong, the owner is told in words and the log has the rest.
    except Exception:
        current_app.logger.exception("The refresh failed")
        flash(_broke_down(conn, before), "error")
    else:
        _say(result)


@bp.post("/prices/refresh")
@login_required
def refresh() -> ResponseReturnValue:
    back = safe_next_url(request.form.get("next"))
    sent = request.form.get("submission_id", "")
    if not SUBMISSION_ID.fullmatch(sent):
        flash(UNSENDABLE, "error")
        return redirect(back)
    conn = get_db()
    if _claim(conn, sent, back):
        _refresh(conn)
    else:
        _say_how_it_stands(conn)
    return redirect(back)
