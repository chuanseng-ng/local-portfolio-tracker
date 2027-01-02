"""One instrument: its position, its transactions and its details; adding one."""

from __future__ import annotations

import secrets
from collections.abc import Mapping
from decimal import Decimal

from flask import (
    Blueprint,
    abort,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    url_for,
)
from flask.typing import ResponseReturnValue

from domain.holdings import load_holding
from feed.base import Feed
from repository import instruments, markets, transactions
from repository.instruments import Instrument
from routes.instrument_form import (
    CATEGORIES,
    MAX_LENGTHS,
    AlreadySaved,
    Check,
    Refused,
    Saved,
    find_market,
    submit,
)
from routes.portfolio import (
    MARKET_LABELS,
    SUBMISSION_ID,
    UNSENDABLE,
    today,
    trade_total,
    written_off,
)
from setup.auth import login_required
from setup.db import get_db

bp = Blueprint("instrument", __name__)

# Where "then" may ask a new instrument to lead: back to the form that sent us.
_THEN = "transaction"


def _stored_form(instrument: Instrument) -> dict[str, str]:
    def text(number: Decimal | None) -> str:
        return "" if number is None else format(number, "f")

    return {
        "name": instrument.name,
        "category": instrument.category,
        "sector": instrument.sector or "",
        "ticker": instrument.ticker or "",
        "manual_price": text(instrument.manual_price),
        "annual_dividend_per_unit": text(instrument.annual_dividend_per_unit),
        "unlisted": "1" if instrument.unlisted else "",
    }


def _page(
    instrument: Instrument,
    form: Mapping[str, str],
    errors: dict[str, str],
    check: Check | None = None,
) -> str:
    conn = get_db()
    market = find_market(conn, instrument.market_code)
    assert market  # noqa: S101 - the database holds it to one of them
    # A negative limit means no limit to SQLite.
    history = transactions.list_filtered(conn, instrument_id=instrument.id, limit=-1)
    # With the box ticked the script sends no ticker. A refused form still holds
    # the saved one, so that unticking does not drop it unsaid.
    if form.get("unlisted") and not form.get("ticker"):
        form = dict(form) | {"ticker": instrument.ticker or ""}
    return render_template(
        "instrument.html",
        instrument=instrument,
        market=market,
        market_label=MARKET_LABELS.get(market.code, market.code),
        labels=MARKET_LABELS,
        holding=load_holding(conn, instrument, today()),
        history=[(txn, trade_total(txn)) for txn in history],
        losses=written_off(conn, history),
        categories=CATEGORIES,
        max_lengths=MAX_LENGTHS,
        form={"name": instrument.name} | dict(form),
        errors=errors,
        check=check,
        submission_id=secrets.token_urlsafe(16),
    )


def _new_page(
    form: Mapping[str, str], errors: dict[str, str], check: Check | None = None
) -> str:
    listed = markets.list_markets(get_db())
    return render_template(
        "instrument_form.html",
        form=form,
        errors=errors,
        check=check,
        markets=listed,
        codes=[market.code for market in listed],
        labels=MARKET_LABELS,
        categories=CATEGORIES,
        max_lengths=MAX_LENGTHS,
        then=_THEN if form.get("then") == _THEN else None,
        submission_id=secrets.token_urlsafe(16),
    )


def _find(instrument_id: int) -> Instrument:
    # SQLite cannot even be asked about a number beyond 64 bits.
    found = instruments.get(get_db(), instrument_id) if instrument_id < 2**63 else None
    if found is None:
        abort(404)
    return found


def _submit(
    instrument: Instrument | None, sent: str, saved_url: str
) -> Saved | AlreadySaved | Refused:
    feed: Feed | None = current_app.extensions["feed"]
    return submit(get_db(), request.form, instrument, feed, today(), sent, saved_url)


def _already_saved(url: str) -> ResponseReturnValue:
    flash("That form was already saved; nothing more was changed.")
    return redirect(url)


@bp.get("/instruments/new")
@login_required
def new() -> ResponseReturnValue:
    form = {
        "market": request.args.get("market", "SGD"),
        "category": "Growth",
        "then": request.args.get("then", ""),
    }
    return _new_page(form, {})


@bp.post("/instruments/new")
@login_required
def create() -> ResponseReturnValue:
    sent = request.form.get("submission_id", "")
    if not SUBMISSION_ID.fullmatch(sent):
        return _new_page(request.form, {"form": UNSENDABLE}), 400
    back = request.form.get("then") == _THEN
    # A repeat of the form goes where the first one led.
    saved_url = (
        url_for("transaction.new") + "?instrument={}" if back else "/instruments/{}"
    )
    match _submit(None, sent, saved_url):
        case Saved(instrument_id):
            flash("Instrument added.")
            return redirect(saved_url.format(instrument_id))
        case AlreadySaved(url):
            return _already_saved(url)
        case Refused(errors, check):
            return _new_page(request.form, errors, check)


@bp.get("/instruments/<int:instrument_id>")
@login_required
def show(instrument_id: int) -> ResponseReturnValue:
    instrument = _find(instrument_id)
    return _page(instrument, _stored_form(instrument), {})


@bp.post("/instruments/<int:instrument_id>")
@login_required
def edit(instrument_id: int) -> ResponseReturnValue:
    instrument = _find(instrument_id)
    sent = request.form.get("submission_id", "")
    if not SUBMISSION_ID.fullmatch(sent):
        return _page(instrument, request.form, {"form": UNSENDABLE}), 400
    url = url_for("instrument.show", instrument_id=instrument.id)
    match _submit(instrument, sent, url):
        case Saved():
            flash("Details saved.")
            return redirect(url)
        case AlreadySaved(first):
            return _already_saved(first)
        case Refused(errors, check):
            return _page(instrument, request.form, errors, check)
