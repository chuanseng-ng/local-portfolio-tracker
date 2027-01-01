"""Checking a typed transaction and working out its effect.

The preview and the save both go through ``evaluate``, so that what is shown
before saving is what gets saved.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any, Literal, get_args

from domain.ledger import LedgerError, Position, Txn, apply, compute_position
from repository import instruments, markets, transactions
from repository.instruments import Instrument
from repository.markets import Market
from repository.transactions import TxnRow
from routes.instrument_form import CATEGORIES
from routes.portfolio import plain, today, trade_total
from setup.money import fmt_money, fmt_price, fmt_units, parse_decimal, trend

TxnType = Literal["Buy", "Sell", "Div", "Split"]
TYPES: tuple[TxnType, ...] = get_args(TxnType)
NEW_INSTRUMENT = "new"
_UNITS_DP = 8
_PRICE_DP = 6
MAX_NAME = 80
MAX_REMARKS = 200
_ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_ID = re.compile(r"[0-9]{1,12}")
_TOTAL_LABELS = {"Buy": "You pay", "Sell": "You receive", "Div": "You receive"}
# What each type is called where a button or message speaks of one.
NOUNS: dict[TxnType, str] = {
    "Buy": "buy",
    "Sell": "sale",
    "Div": "dividend",
    "Split": "split",
}
BREAKS_LATER = "This would break a later transaction."


@dataclass(frozen=True)
class NewInstrument:
    name: str
    market_code: str
    category: str


@dataclass
class Change:
    """A submitted form, checked. Only one without errors may be saved."""

    errors: dict[str, str] = field(default_factory=dict)
    txn: Txn | None = None
    instrument: Instrument | None = None  # an existing one
    new_instrument: NewInstrument | None = None
    remarks: str | None = None
    market: Market | None = None
    held: Decimal | None = None  # units just before this one, on its date
    oversell: bool = False  # a sale of more than that
    before: Position | None = None
    after: Position | None = None
    realised: Decimal | None = None  # by this sale alone


def find_row(conn: sqlite3.Connection, text: str) -> TxnRow | None:
    return transactions.get(conn, int(text)) if is_id(text) else None


def is_id(text: str) -> bool:
    # The length is checked first: int() refuses a few thousand digits, and
    # SQLite a number beyond 64 bits.
    return bool(_ID.fullmatch(text))


def snapshot(row: TxnRow) -> dict[str, str | None]:
    """A saved row's stored values, as text."""

    def text(number: Decimal | None) -> str | None:
        return None if number is None else str(number)

    return {
        "date": row.date.isoformat(),
        "type": row.type,
        "units": str(row.units),
        "price": str(row.price),
        "fees": str(row.fees),
        "split_ratio": text(row.split_ratio),
        "split_new": text(row.split_new),
        "split_old": text(row.split_old),
        "remarks": row.remarks,
        "created_at": row.created_at,
    }


def row_version(row: TxnRow) -> str:
    """Changes when anything stored about the transaction does."""
    stored = [row.id, row.instrument_id, snapshot(row)]
    return hashlib.sha256(json.dumps(stored).encode()).hexdigest()[:32]


def parse_date(text: str) -> date | None:
    if not _ISO_DATE.fullmatch(text):
        return None
    try:
        day = date.fromisoformat(text)
    except ValueError:
        return None
    return day if day.year >= 1900 else None


def _number(
    change: Change,
    form: Mapping[str, str],
    name: str,
    max_dp: int,
    allow_zero: bool = False,
) -> Decimal:
    try:
        return parse_decimal(form.get(name, ""), max_dp=max_dp, allow_zero=allow_zero)
    except ValueError as error:
        change.errors[name] = str(error)
        return Decimal(0)


def _find_instrument(
    conn: sqlite3.Connection,
    change: Change,
    form: Mapping[str, str],
    editing: TxnRow | None,
) -> str | None:
    """Fill in the instrument and return its market code."""
    choice = form.get("instrument_id", "")
    if editing:  # a transaction stays with its instrument
        change.instrument = instruments.get(conn, editing.instrument_id)
    elif choice == NEW_INSTRUMENT:
        return _new_instrument(conn, change, form)
    elif is_id(choice):
        change.instrument = instruments.get(conn, int(choice))
    if change.instrument is None:
        change.errors["instrument_id"] = "Choose an instrument"
        return None
    return change.instrument.market_code


def _new_instrument(
    conn: sqlite3.Connection, change: Change, form: Mapping[str, str]
) -> str | None:
    name = " ".join(form.get("new_name", "").split())
    code = form.get("new_market", "")
    category = form.get("new_category", "")
    known = code in {market.code for market in markets.list_markets(conn)}
    if not name:
        change.errors["new_name"] = "Enter a name"
    elif len(name) > MAX_NAME:
        change.errors["new_name"] = f"At most {MAX_NAME} characters"
    elif known and instruments.find_by_name(conn, code, name):
        change.errors["new_name"] = "Already there: choose it from the list"
    if not known:
        change.errors["new_market"] = "Choose a market"
    if category not in CATEGORIES:
        change.errors["new_category"] = "Choose a category"
    change.new_instrument = NewInstrument(name, code, category)
    return code if known else None


def _read_txn(
    change: Change,
    form: Mapping[str, str],
    kind: TxnType,
    day: date,
    txn_id: int | None,
) -> Txn:
    units = price = fees = Decimal(0)
    ratio: Decimal | None = None
    new = old = None
    if kind == "Split":
        new = _number(change, form, "split_new", _UNITS_DP)
        old = _number(change, form, "split_old", _UNITS_DP)
        if new and old:
            ratio = new / old
    else:
        units = _number(change, form, "units", _UNITS_DP)
        price = _number(change, form, "price", _PRICE_DP)
        if kind != "Div" and form.get("fees", "").strip():
            fees = _number(change, form, "fees", _PRICE_DP, allow_zero=True)
    return Txn(txn_id, day, kind, units, price, fees, ratio, new, old)


def _before_on_day(history: list[Txn], day: date, editing: TxnRow | None) -> list[Txn]:
    """The transactions that come before one of this date, in ledger order."""
    if editing is None or editing.id is None:  # a new one goes last on its day
        return [t for t in history if t.date <= day]
    return [t for t in history if (t.date, t.id or 0) < (day, editing.id)]


def evaluate(
    conn: sqlite3.Connection,
    form: Mapping[str, str],
    editing: TxnRow | None = None,
) -> Change:
    """Check a submitted form against the instrument's whole history."""
    change = Change()
    code = _find_instrument(conn, change, form, editing)
    change.market = next(
        (m for m in markets.list_markets(conn) if m.code == code), None
    )

    history = (
        transactions.list_for_instrument(conn, change.instrument.id)
        if change.instrument
        else []
    )
    others = [t for t in history if editing is None or t.id != editing.id]
    if change.instrument or change.new_instrument:
        change.before = compute_position(history)

    now = today()
    day = parse_date(form.get("date", "").strip())
    if day is None:
        change.errors["date"] = "Enter a date"
    elif day > now:
        change.errors["date"] = "Date cannot be in the future"

    earlier: Position | None = None
    if day is not None and change.before is not None:
        try:
            earlier = compute_position(_before_on_day(others, day, editing))
        except LedgerError:
            pass  # removing the edited row breaks it; reported below
        else:
            change.held = earlier.units

    change.remarks = form.get("remarks", "").strip() or None
    if change.remarks and len(change.remarks) > MAX_REMARKS:
        change.errors["remarks"] = f"At most {MAX_REMARKS} characters"

    kind = next((t for t in TYPES if t == form.get("type")), None)
    if kind is None:
        change.errors["type"] = "Choose Buy, Sell, Div or Split"
        return change
    txn = _read_txn(change, form, kind, day or now, editing.id if editing else None)
    # Said whatever else is wrong, so that it shows as soon as it is typed.
    if kind == "Sell" and earlier is not None and txn.units > earlier.units:
        change.oversell = True
        change.errors["units"] = (
            f"You hold {fmt_units(earlier.units)} on this date. "
            f"You cannot sell {fmt_units(txn.units)}."
        )
    if change.errors or change.before is None:
        return change

    try:
        change.after = compute_position([*others, txn])
    except LedgerError as error:
        if error.txn_index == len(others):  # the typed one itself
            change.errors["units" if kind == "Sell" else "form"] = error.message
        else:
            change.errors["form"] = f"{BREAKS_LATER} {error.message}"
        return change
    change.txn = txn
    if kind == "Sell" and earlier is not None:
        change.realised = apply(earlier, txn).realised - earlier.realised
    return change


def removal_error(conn: sqlite3.Connection, row: TxnRow) -> str | None:
    """Why ``row`` cannot be taken out of its history, if it cannot."""
    history = transactions.list_for_instrument(conn, row.instrument_id)
    try:
        compute_position([t for t in history if t.id != row.id])
    except LedgerError as error:
        return f"Deleting this would break a later transaction. {error.message}"
    return None


def _figures(position: Position) -> dict[str, str]:
    avg = position.avg_cost
    return {
        "units": fmt_units(position.units),
        "avg_cost": "–" if avg is None else fmt_price(avg),
    }


def preview_payload(change: Change) -> dict[str, Any]:
    """The effect of a change, as strings ready to show."""
    symbol = change.market.symbol if change.market else ""
    total = realised = realised_trend = None
    total_label = ""
    if change.txn and (amount := trade_total(change.txn)) is not None:
        total = fmt_money(amount, symbol)
        total_label = _TOTAL_LABELS[change.txn.type]
    if change.realised is not None:
        realised_trend = trend(change.realised)
        sign = "+" if realised_trend == "gain" else ""
        realised = sign + fmt_money(change.realised, symbol)
    return {
        "ok": not change.errors,
        "errors": change.errors,
        "oversell": change.oversell,
        "symbol": symbol,
        "held": None if change.held is None else plain(change.held),
        "before": None if change.before is None else _figures(change.before),
        "after": None if change.after is None else _figures(change.after),
        "realised": realised,
        "realised_trend": realised_trend,
        "total": total,
        "total_label": total_label,
    }


def stored_form(row: TxnRow) -> dict[str, str]:
    """A saved transaction as the form's fields."""
    split = row.type == "Split"
    return {
        "type": row.type,
        "instrument_id": str(row.instrument_id),
        "date": row.date.isoformat(),
        "units": "" if split else plain(row.units),
        "price": "" if split else plain(row.price),
        "fees": plain(row.fees) if row.fees else "",
        "split_new": "" if row.split_new is None else plain(row.split_new),
        "split_old": "" if row.split_old is None else plain(row.split_old),
        "remarks": row.remarks or "",
    }
