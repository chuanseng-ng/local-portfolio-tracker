"""One instrument: its position, its transactions and its editable details."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from flask import (
    Blueprint,
    abort,
    flash,
    redirect,
    render_template,
    request,
    url_for,
)
from flask.typing import ResponseReturnValue

from repository import instruments, markets, transactions
from repository.instruments import Instrument
from repository.transactions import TxnRow
from routes.portfolio import MARKET_LABELS, load_holding
from setup.auth import login_required
from setup.db import get_db
from setup.money import parse_decimal

bp = Blueprint("instrument", __name__)

CATEGORIES = ("Dividend", "Growth", "Cold Storage", "Archive", "Cash")
_PRICE_DP = 6
_MAX_TEXT = 100


@dataclass(frozen=True)
class Details:
    category: str
    sector: str | None
    ticker: str | None
    manual_price: Decimal | None
    annual_dividend_per_unit: Decimal | None


def _read_details(form: Mapping[str, str]) -> tuple[Details | None, dict[str, str]]:
    """The submitted details, or a message for each field that is wrong."""
    errors: dict[str, str] = {}
    category = form.get("category", "")
    if category not in CATEGORIES:
        errors["category"] = "Choose a category"

    texts: dict[str, str | None] = {}
    for field in ("sector", "ticker"):
        text = form.get(field, "").strip()
        if len(text) > _MAX_TEXT:
            errors[field] = f"At most {_MAX_TEXT} characters"
        texts[field] = text or None

    numbers: dict[str, Decimal | None] = {}
    for field, allow_zero in (
        ("manual_price", False),
        ("annual_dividend_per_unit", True),
    ):
        text = form.get(field, "").strip()
        numbers[field] = None
        if text:
            try:
                numbers[field] = parse_decimal(
                    text, max_dp=_PRICE_DP, allow_zero=allow_zero
                )
            except ValueError as error:
                errors[field] = str(error)

    if errors:
        return None, errors
    details = Details(
        category,
        texts["sector"],
        texts["ticker"],
        numbers["manual_price"],
        numbers["annual_dividend_per_unit"],
    )
    return details, errors


def _stored_form(instrument: Instrument) -> dict[str, str]:
    def text(number: Decimal | None) -> str:
        return "" if number is None else format(number, "f")

    return {
        "category": instrument.category,
        "sector": instrument.sector or "",
        "ticker": instrument.ticker or "",
        "manual_price": text(instrument.manual_price),
        "annual_dividend_per_unit": text(instrument.annual_dividend_per_unit),
    }


def _total(txn: TxnRow) -> Decimal | None:
    """The money that changed hands; a split moves none."""
    match txn.type:
        case "Buy":
            return txn.units * txn.price + txn.fees
        case "Sell":
            return txn.units * txn.price - txn.fees
        case "Div":
            return txn.units * txn.price
        case _:
            return None


def _page(
    instrument: Instrument, form: Mapping[str, str], errors: dict[str, str]
) -> str:
    conn = get_db()
    market = next(
        m for m in markets.list_markets(conn) if m.code == instrument.market_code
    )
    # A negative limit means no limit to SQLite.
    history = transactions.list_filtered(conn, instrument_id=instrument.id, limit=-1)
    return render_template(
        "instrument.html",
        instrument=instrument,
        market=market,
        market_label=MARKET_LABELS.get(market.code, market.code),
        holding=load_holding(conn, instrument, date.today()),
        history=[(txn, _total(txn)) for txn in history],
        categories=CATEGORIES,
        form=form,
        errors=errors,
    )


def _find(instrument_id: int) -> Instrument:
    # SQLite cannot even be asked about a number beyond 64 bits.
    found = instruments.get(get_db(), instrument_id) if instrument_id < 2**63 else None
    if found is None:
        abort(404)
    return found


@bp.get("/instruments/<int:instrument_id>")
@login_required
def show(instrument_id: int) -> ResponseReturnValue:
    instrument = _find(instrument_id)
    return _page(instrument, _stored_form(instrument), {})


@bp.post("/instruments/<int:instrument_id>")
@login_required
def edit(instrument_id: int) -> ResponseReturnValue:
    instrument = _find(instrument_id)
    details, errors = _read_details(request.form)
    if details is None:
        return _page(instrument, request.form, errors)
    conn = get_db()
    instruments.update_details(conn, instrument.id, **vars(details))
    conn.commit()
    flash("Details saved")
    return redirect(url_for("instrument.show", instrument_id=instrument.id))
