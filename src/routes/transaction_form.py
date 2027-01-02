"""Checking a typed transaction and working out its effect.

The preview and the save both go through ``evaluate``, so that what is shown
before saving is what gets saved.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Literal, get_args

from domain.cash import CashEntry, balance, trade_entries
from domain.conversion import BASE_CURRENCY
from domain.holdings import rate_to_base
from domain.ledger import LedgerError, Position, Txn, apply, compute_position
from repository import cash_entries, instruments, markets, transactions
from repository.instruments import Instrument
from repository.markets import Market
from repository.transactions import TxnRow
from routes.instrument_form import CATEGORIES
from routes.portfolio import plain, today, trade_total
from setup.money import (
    as_typed,
    fmt_money,
    fmt_price,
    fmt_units,
    parse_decimal,
    trend,
)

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
# Nothing about an expired instrument's history is changed until it is not.
UNDO_EXPIRY_FIRST = "Undo the expiry first."
RATE_NEEDED = "Enter the exchange rate, or untick the cash ledger box."
# Said instead once the rate on file has been filled in for the owner to see.
RATE_OFFERED = "Check the exchange rate, then save again."
# A rate from further off the trade's date than this is not that day's.
_RATE_NEAR_DAYS = 7
_RATE_DP = 8
_BASE_SYMBOL = "S$"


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
    # The trade's entries in the cash ledger, as they will be and as they are.
    cash: list[CashEntry] = field(default_factory=list)
    cash_before: list[CashEntry] = field(default_factory=list)
    cash_nil: bool = False  # to be recorded, but it comes to nothing
    editing: bool = False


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


def row_version(row: TxnRow, linked: Sequence[CashEntry] = ()) -> str:
    """Changes when anything stored about the transaction does, its cash
    entries included."""
    stored: list[object] = [row.id, row.instrument_id, snapshot(row)]
    stored += [
        [e.link_role, e.date.isoformat(), str(e.amount), str(e.conversion_ratio)]
        for e in linked
    ]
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
        text = as_typed(form.get(name, ""))
        return parse_decimal(text, max_dp=max_dp, allow_zero=allow_zero)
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


def rate_on_file(
    conn: sqlite3.Connection, currency: str
) -> tuple[Decimal, date] | None:
    """The latest rate to the base currency, to the places a form takes, and the
    day it is from. The base currency itself has none.
    """
    rate, day = rate_to_base(conn, currency) or (Decimal(0), None)
    if day is None:
        return None
    if -int(rate.as_tuple().exponent) > _RATE_DP:
        rate = rate.quantize(Decimal(1).scaleb(-_RATE_DP), rounding=ROUND_HALF_UP)
    return rate, day


def rate_is_far(day: date | None, rate_day: date) -> bool:
    """Whether the rate's day is too far from the trade's to be its rate."""
    return day is not None and abs((day - rate_day).days) > _RATE_NEAR_DAYS


def _read_rate(
    conn: sqlite3.Connection, change: Change, form: Mapping[str, str]
) -> Decimal | None:
    """What one of the trade's currency is worth, as the form says.

    Never taken from file unseen: a foreign trade needs it in the form.
    """
    assert change.market  # noqa: S101 - the caller has seen to it
    currency = change.market.currency
    if currency == BASE_CURRENCY:
        return Decimal(1)
    text = form.get("cash_rate", "").strip()
    # A rate filled in for one currency, before another instrument was chosen.
    if form.get("cash_rate_for") not in (None, "", currency):
        text = ""
    if not text:
        change.errors["cash_rate"] = RATE_NEEDED
        return None
    try:
        return parse_decimal(as_typed(text, _BASE_SYMBOL), max_dp=_RATE_DP)
    except ValueError as error:
        change.errors["cash_rate"] = str(error)
        return None


def _add_cash(
    conn: sqlite3.Connection,
    change: Change,
    form: Mapping[str, str],
    editing: TxnRow | None,
) -> None:
    """Fill in what the trade is to have in the cash ledger."""
    if editing and editing.id is not None:
        change.editing = True
        change.cash_before = cash_entries.for_transaction(conn, editing.id)
    kind = form.get("type")
    if not form.get("cash_record") or kind == "Split" or change.market is None:
        return
    ratio = _read_rate(conn, change, form)
    if ratio is None or change.txn is None:
        return
    if change.new_instrument:
        asset = change.new_instrument.name
    else:
        assert change.instrument  # noqa: S101 - a trade has one
        asset = change.instrument.name
    change.cash = trade_entries(
        change.txn.type,
        trade_total(change.txn),
        ratio,
        bool(form.get("cash_new_money")),
        date=change.txn.date,
        asset=asset,
        transaction_id=(editing and editing.id) or 0,  # set when saved
    )
    change.cash_nil = not change.cash


def evaluate(
    conn: sqlite3.Connection,
    form: Mapping[str, str],
    editing: TxnRow | None = None,
) -> Change:
    """Check a submitted form against the instrument's whole history."""
    change = _evaluate_trade(conn, form, editing)
    _add_cash(conn, change, form, editing)
    return change


def _expired_refusal(expired: date, day: date | None, adding: bool) -> str:
    if adding and day is not None and day >= expired:
        return (
            f"This expired on {expired.day} {expired:%b %Y}. "
            "Undo the expiry to add a later transaction."
        )
    return UNDO_EXPIRY_FIRST


def _evaluate_trade(
    conn: sqlite3.Connection,
    form: Mapping[str, str],
    editing: TxnRow | None,
) -> Change:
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

    # Said alone: nothing else about the form matters while it stands.
    if change.instrument and (expired := change.instrument.expired_on):
        change.errors["form"] = _expired_refusal(expired, day, editing is None)
        return change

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
    instrument = instruments.get(conn, row.instrument_id)
    if instrument and instrument.expired_on:
        # One dated after the entry that closed it is in the way of undoing the
        # expiry, which asks for it to be removed.
        closing = transactions.closing_of(conn, row.instrument_id)
        if not closing or (row.date, row.id or 0) < (closing.date, closing.id or 0):
            return UNDO_EXPIRY_FIRST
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
        **_cash_figures(change),
    }


def cash_change(amount: Decimal) -> tuple[str | None, str | None]:
    """A change of the cash balance, as its size and which way it goes."""
    way = trend(amount)
    if way == "flat":
        return None, None
    return fmt_money(abs(amount), _BASE_SYMBOL), "up" if way == "gain" else "down"


def removed_sentence(entries: int) -> str:
    """That a trade's cash entries go, which the balance alone may not show."""
    if entries == 1:
        return "Its cash ledger entry is removed."
    return f"Its {entries} cash ledger entries are removed."


def _cash_figures(change: Change) -> dict[str, Any]:
    """What saving would do to the cash ledger."""
    found: dict[str, Any] = {"cash_in": None, "cash_out": None}
    for entry in change.cash:
        name = "cash_in" if entry.flow == "Inflow" else "cash_out"
        found[name] = fmt_money(entry.amount, _BASE_SYMBOL)
    amount = way = None
    # Only a change to what is there already is worth saying.
    if change.editing and change.txn and "cash_rate" not in change.errors:
        amount, way = cash_change(balance(change.cash) - balance(change.cash_before))
    removed = None
    gone = change.cash_before and not change.cash  # only an edit has any before
    if gone and change.txn and "cash_rate" not in change.errors:
        removed = removed_sentence(len(change.cash_before))
    return found | {
        "cash_nil": change.cash_nil,
        "cash_removed": removed,
        "cash_change": amount,
        "cash_way": way,
    }


def stored_form(row: TxnRow, linked: Sequence[CashEntry] = ()) -> dict[str, str]:
    """A saved transaction as the form's fields, its cash entries included."""
    split = row.type == "Split"
    ratio = linked[0].conversion_ratio if linked else None
    injected = any(entry.link_role == "injection" for entry in linked)
    return {
        "cash_record": "1" if linked else "",
        "cash_new_money": "1" if injected else "",
        # The rate that was used, not today's.
        "cash_rate": "" if ratio is None else plain(ratio),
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
