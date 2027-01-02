"""Checking a typed unlisted fund or CPF balance, and putting one back."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Mapping
from dataclasses import asdict, replace
from datetime import date
from decimal import Decimal
from typing import Any

from domain.cash import cents
from repository import other_assets
from repository.other_assets import ACCOUNTS, RetirementBalance, UnlistedFund
from routes.cash_form import finer_than_cents
from routes.portfolio import plain, today
from routes.transaction_form import parse_date
from setup.money import as_typed, parse_decimal

# What the undo entry of a deleted row is marked with.
DELETED_FUND = "fund_delete"
DELETED_BALANCE = "balance_delete"
OTHER = "Other"
MAX_NAME = 100
MAX_REMARKS = 200
_NO_NAME = "Enter a name."
_NAME_TAKEN = "A fund with this name already exists."
_ACCOUNT_TAKEN = "This account already has a balance. Update it instead."
_NOT_A_NUMBER = "Enter the amount as a number, such as 1000.50."
_NEGATIVE = "Enter an amount of 0 or more."


def longest(limit: int, stored: str | None) -> int:
    """An imported name or remark may be longer than one typed here, and may
    stay as long as it is.
    """
    return max(limit, len(stored or ""))


def _one_line(text: str) -> str:
    return " ".join(text.split())


def _amount(
    form: Mapping[str, str], name: str, symbol: str, errors: dict[str, str]
) -> Decimal:
    try:
        typed = as_typed(form.get(name, ""), symbol)
        return cents(parse_decimal(typed, max_dp=2, allow_zero=True)).copy_abs()
    except ValueError as error:
        said = {"Must be 0 or more": _NEGATIVE, "Number is too large": str(error)}
        errors[name] = said.get(str(error), _NOT_A_NUMBER)
        return Decimal(0)


def _day(form: Mapping[str, str], errors: dict[str, str]) -> date:
    day = parse_date(form.get("as_of", "").strip())
    if day is None:
        errors["as_of"] = "Enter a date."
    elif day > today():
        errors["as_of"] = "Dates in the future are not allowed."
    return day or today()


def _remarks(
    form: Mapping[str, str], stored: str | None, errors: dict[str, str]
) -> str | None:
    remarks = form.get("remarks", "").strip() or None
    limit = longest(MAX_REMARKS, stored)
    if remarks and len(remarks) > limit:
        errors["remarks"] = f"At most {limit} characters"
    return remarks


def evaluate_fund(
    conn: sqlite3.Connection,
    form: Mapping[str, str],
    symbols: Mapping[str, str],
    editing: UnlistedFund | None = None,
) -> tuple[UnlistedFund | None, dict[str, str]]:
    """The fund a submitted form asks for, or what is wrong with it.

    ``symbols`` are those of the currencies a fund may be in.
    """
    errors: dict[str, str] = {}
    name = _one_line(form.get("name", ""))
    old = _one_line(editing.name) if editing else None
    limit = longest(MAX_NAME, old)
    if not name:
        errors["name"] = _NO_NAME
    elif len(name) > limit:
        errors["name"] = f"At most {limit} characters"
    # Imported funds may share a name, and keep it.
    elif (
        old is None or name.casefold() != old.casefold()
    ) and other_assets.fund_name_taken(conn, name, editing.id if editing else None):
        errors["name"] = _NAME_TAKEN
    currency = form.get("currency", "")
    if currency not in symbols:
        errors["currency"] = "Choose a currency."
    symbol = symbols.get(currency, "")
    cost = _amount(form, "cost", symbol, errors)
    value = _amount(form, "value", symbol, errors)
    day = _day(form, errors)
    remarks = _remarks(form, editing.remarks if editing else None, errors)
    if errors:
        return None, errors
    return UnlistedFund(None, name, currency, cost, value, remarks, day), errors


def evaluate_balance(
    conn: sqlite3.Connection,
    form: Mapping[str, str],
    editing: RetirementBalance | None = None,
) -> tuple[RetirementBalance | None, dict[str, str]]:
    """The balance a submitted form asks for, or what is wrong with it."""
    errors: dict[str, str] = {}
    chosen = form.get("account", "")
    field = "account"
    account = chosen
    old = _one_line(editing.account) if editing else None
    if chosen == OTHER:
        field = "account_name"
        account = _one_line(form.get(field, ""))
        limit = longest(MAX_NAME, old)
        if not account:
            errors[field] = _NO_NAME
        elif len(account) > limit:
            errors[field] = f"At most {limit} characters"
        # A listed account typed by hand is that account.
        account = next(
            (a for a in ACCOUNTS if a.casefold() == account.casefold()), account
        )
    elif chosen not in ACCOUNTS:
        errors[field] = "Choose an account."
    # Imported balances may share an account, and keep it.
    if (
        field not in errors
        and (old is None or account.casefold() != old.casefold())
        and other_assets.account_taken(conn, account, editing.id if editing else None)
    ):
        errors[field] = _ACCOUNT_TAKEN
    amount = _amount(form, "amount", "S$", errors)
    day = _day(form, errors)
    remarks = _remarks(form, editing.remarks if editing else None, errors)
    if errors:
        return None, errors
    return RetirementBalance(None, account, amount, remarks, day), errors


def _field(amount: Decimal) -> str:
    # Saved as it stands, a finer amount is stored as it is shown here.
    return plain(cents(amount) if finer_than_cents(amount) else amount)


def fund_fields(fund: UnlistedFund) -> dict[str, str]:
    """A saved fund as the form's fields, dated today for the new figure."""
    return {
        "name": fund.name,
        "currency": fund.currency,
        "cost": _field(fund.cost),
        "value": _field(fund.value),
        "as_of": today().isoformat(),
        "remarks": fund.remarks or "",
    }


def balance_fields(balance: RetirementBalance) -> dict[str, str]:
    listed = balance.account in ACCOUNTS
    return {
        "account": balance.account if listed else OTHER,
        "account_name": "" if listed else balance.account,
        "amount": _field(balance.amount),
        "as_of": today().isoformat(),
        "remarks": balance.remarks or "",
    }


def snapshot(item: UnlistedFund | RetirementBalance) -> dict[str, Any]:
    """A row's stored values, fit to be kept as JSON."""
    return {
        key: str(value) if isinstance(value, Decimal | date) else value
        for key, value in asdict(item).items()
    }


def version(item: UnlistedFund | RetirementBalance) -> str:
    """Changes when anything stored about the row does."""
    stored = json.dumps(snapshot(item))
    return hashlib.sha256(stored.encode()).hexdigest()[:32]


def put_fund_back(conn: sqlite3.Connection, stored: Mapping[str, Any]) -> None:
    """Store a removed fund again, with its id unless another has taken it."""
    fund = UnlistedFund(
        **{
            **stored,
            "cost": Decimal(stored["cost"]),
            "value": Decimal(stored["value"]),
            "as_of": date.fromisoformat(stored["as_of"]),
        }
    )
    if fund.id is not None and other_assets.get_fund(conn, fund.id):
        fund = replace(fund, id=None)
    other_assets.add_fund(conn, fund)


def put_balance_back(conn: sqlite3.Connection, stored: Mapping[str, Any]) -> None:
    balance = RetirementBalance(
        **{
            **stored,
            "amount": Decimal(stored["amount"]),
            "as_of": date.fromisoformat(stored["as_of"]),
        }
    )
    if balance.id is not None and other_assets.get_balance(conn, balance.id):
        balance = replace(balance, id=None)
    # It may be one of two an import gave the account.
    other_assets.add_balance(conn, balance, allow_duplicate=True)
