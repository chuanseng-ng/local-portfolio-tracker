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
from routes.transaction_form import MAX_NAME, MAX_REMARKS, parse_date
from setup.money import parse_decimal

# What the undo entry of a deleted cash entry is marked with.
DELETED = "cash_delete"
DIRECTIONS = {"Inflow": "Money in", "Outflow": "Money out"}
# "Money Injection" is written "Money injection"; one the app does not list (an
# imported row's) is written as it is.
LABELS = {name: name.capitalize() for names in FLOWS.values() for name in names}
_AMOUNT = "Enter an amount above 0."


def label(entry: CashEntry) -> str:
    """What the entry was for."""
    return LABELS.get(entry.sub_flow, entry.sub_flow) or DIRECTIONS[entry.flow]


def _amount(text: str, errors: dict[str, str]) -> Decimal:
    try:
        amount = cents(parse_decimal(text, max_dp=8))
    except ValueError as error:
        plainly = str(error) in ("Enter a number", "Must be more than 0")
        errors["amount"] = _AMOUNT if plainly else str(error)
        return Decimal(0)
    if not amount:
        errors["amount"] = _AMOUNT
    return amount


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
    if asset and len(asset) > MAX_NAME:
        errors["related_asset"] = f"At most {MAX_NAME} characters"
    remarks = form.get("remarks", "").strip() or None
    if remarks and len(remarks) > MAX_REMARKS:
        errors["remarks"] = f"At most {MAX_REMARKS} characters"
    if errors or day is None:
        return None, errors
    return CashEntry(None, day, flow, sub_flow, amount, asset, None, remarks), errors


def stored_form(entry: CashEntry) -> dict[str, str]:
    """A saved entry as the form's fields."""
    return {
        "date": entry.date.isoformat(),
        "flow": entry.flow,
        "sub_flow": entry.sub_flow,
        "amount": plain(entry.amount),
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


def restore(conn: sqlite3.Connection, undo: Mapping[str, Any]) -> None:
    """Put a deleted entry back, with its id unless another has taken it."""
    entry = restored(undo["entry"])
    if entry.id is not None and cash_entries.get(conn, entry.id):
        entry = replace(entry, id=None)
    cash_entries.add(conn, entry)
