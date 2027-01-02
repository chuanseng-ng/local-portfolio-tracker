"""Checking a typed cash entry, and putting one back."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Mapping
from dataclasses import asdict, replace
from datetime import date
from decimal import Decimal
from typing import Any

from domain.cash import FLOWS, CashEntry, cents
from repository import cash_entries
from routes.portfolio import plain, today
from routes.transaction_form import parse_date
from setup.money import TOO_FINE_FOR_CENTS, as_typed, parse_decimal

# What the undo entry of a deleted cash entry is marked with.
DELETED = "cash_delete"
DIRECTIONS = {"Inflow": "Money in", "Outflow": "Money out"}
# "Money Injection" is written "Money injection"; one the app does not list (an
# imported row's) is written as it is.
LABELS = {name: name.capitalize() for names in FLOWS.values() for name in names}
_AMOUNT = "Enter an amount above 0."
_NOT_A_NUMBER = "Enter the amount as a number, such as 1000.50."
# An imported entry's related asset and remarks may be longer than a trade's.
MAX_ASSET = 200  # as an instrument's name
MAX_CASH_REMARKS = 500
# How many characters of a long stored amount the edit page quotes.
_QUOTED = 12


def label(entry: CashEntry) -> str:
    """What the entry was for."""
    return LABELS.get(entry.sub_flow, entry.sub_flow) or DIRECTIONS[entry.flow]


def _amount(text: str, errors: dict[str, str]) -> Decimal:
    try:
        return cents(parse_decimal(as_typed(text, "S$"), max_dp=2))
    except ValueError as error:
        said = {
            "Must be more than 0": _AMOUNT,
            "Number is too large": str(error),
            TOO_FINE_FOR_CENTS: TOO_FINE_FOR_CENTS,
        }
        errors["amount"] = said.get(str(error), _NOT_A_NUMBER)
        return Decimal(0)


def held_as(entry: CashEntry) -> tuple[str, Decimal] | None:
    """For a stored amount finer than cents: how it reads, and what saving the
    form as it stands would store.
    """
    # An amount that would round to nothing cannot be saved at all.
    return finer_than_cents(entry.amount) if cents(entry.amount) else None


def finer_than_cents(amount: Decimal) -> tuple[str, Decimal] | None:
    """How a stored amount with more than two places reads, and to cents."""
    rounded = cents(amount)
    if rounded == amount:
        return None
    text = f"{amount:,f}"
    shown, count = "", 0
    for character in text:
        count += character != ","
        if count > _QUOTED:
            return shown + "…", rounded
        shown += character
    return shown, rounded


def evaluate(form: Mapping[str, str]) -> tuple[CashEntry | None, dict[str, str]]:
    """The entry a submitted form asks for, or what is wrong with it."""
    errors: dict[str, str] = {}
    day = parse_date(form.get("date", "").strip())
    if day is None:
        errors["date"] = "Enter a date."
    elif day > today():
        errors["date"] = "Dates in the future are not allowed."
    flow = form.get("flow", "")
    sub_flow = form.get("sub_flow", "")
    if sub_flow not in FLOWS.get(flow, ()):
        errors["sub_flow"] = "Choose what the money was for."
    amount = _amount(form.get("amount", ""), errors)
    asset = " ".join(form.get("related_asset", "").split()) or None
    if asset and len(asset) > MAX_ASSET:
        errors["related_asset"] = f"At most {MAX_ASSET} characters"
    remarks = form.get("remarks", "").strip() or None
    if remarks and len(remarks) > MAX_CASH_REMARKS:
        errors["remarks"] = f"At most {MAX_CASH_REMARKS} characters"
    if errors or day is None:
        return None, errors
    return CashEntry(None, day, flow, sub_flow, amount, asset, None, remarks), errors


def stored_form(entry: CashEntry) -> dict[str, str]:
    """A saved entry as the form's fields."""
    return {
        "date": entry.date.isoformat(),
        "flow": entry.flow,
        "sub_flow": entry.sub_flow,
        # Saved as it stands, a finer amount is stored as it is shown here.
        "amount": plain(cents(entry.amount) if held_as(entry) else entry.amount),
        "related_asset": entry.related_asset or "",
        "remarks": entry.remarks or "",
    }


def snapshot(entry: CashEntry) -> dict[str, Any]:
    """An entry's stored values, fit to be kept as JSON."""
    ratio = entry.conversion_ratio
    return asdict(entry) | {
        "date": entry.date.isoformat(),
        "amount": str(entry.amount),
        "conversion_ratio": None if ratio is None else str(ratio),
    }


def restored(stored: Mapping[str, Any]) -> CashEntry:
    ratio = stored["conversion_ratio"]
    return CashEntry(
        **{
            **stored,
            "date": date.fromisoformat(stored["date"]),
            "amount": Decimal(stored["amount"]),
            "conversion_ratio": None if ratio is None else Decimal(ratio),
        }
    )


def version(entry: CashEntry) -> str:
    """Changes when anything stored about the entry does."""
    stored = json.dumps(snapshot(entry))
    return hashlib.sha256(stored.encode()).hexdigest()[:32]


def put_back(conn: sqlite3.Connection, entry: CashEntry) -> None:
    """Store a removed entry again, with its id unless another has taken it."""
    if entry.id is not None and cash_entries.get(conn, entry.id):
        entry = replace(entry, id=None)
    cash_entries.add(conn, entry)
