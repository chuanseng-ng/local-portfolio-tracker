"""Checking a typed other holding or CPF balance, and putting one back."""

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
from repository import markets, other_assets
from repository.other_assets import (
    ACCOUNTS,
    KINDS,
    RetirementBalance,
    UnlistedFund,
)
from routes.cash_form import finer_than_cents
from routes.portfolio import plain, today
from routes.transaction_form import parse_date
from setup.money import TOO_FINE_FOR_CENTS, as_typed, parse_decimal

# What the undo entry of a deleted row is marked with.
DELETED_FUND = "fund_delete"
DELETED_BALANCE = "balance_delete"
OTHER = "Other"
MAX_NAME = 100
MAX_REMARKS = 200
_NO_NAME = "Enter a name."
_NAME_TAKEN = "A holding with this name already exists."
_ACCOUNT_TAKEN = "This account already has a balance. Update it instead."
_NOT_A_NUMBER = "Enter the amount as a number, such as 1000.50."
_NEGATIVE = "Enter an amount of 0 or more."
_NO_MARKET = "No market has {}. Add one on Markets, or choose another currency."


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
        said = {
            "Must be 0 or more": _NEGATIVE,
            "Number is too large": str(error),
            TOO_FINE_FOR_CENTS: TOO_FINE_FOR_CENTS,
        }
        errors[name] = said.get(str(error), _NOT_A_NUMBER)
        return Decimal(0)


def _day(form: Mapping[str, str], errors: dict[str, str]) -> date:
    day = parse_date(form.get("as_of", "").strip())
    if day is None:
        errors["as_of"] = "Enter a date."
    elif day > today():
        errors["as_of"] = "Dates in the future are not allowed."
    return day or today()


def _dated(form: Mapping[str, str], day: date, *, new_amount: bool) -> date:
    """The date to store on an edit. A new figure is of today, unless the owner
    has changed the date the field was filled with.
    """
    left = form.get("as_of", "").strip() == form.get("as_of_was")
    return today() if new_amount and left else day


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
    """The other holding a submitted form asks for, or what is wrong with it.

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
    kind = form.get("kind", "")
    if kind not in KINDS:
        errors["kind"] = "Choose a type."
    currency = form.get("currency", "")
    if editing and currency == editing.currency and currency not in symbols:
        errors["currency"] = _NO_MARKET.format(currency)
    elif currency not in symbols:
        errors["currency"] = "Choose a currency."
    symbol = symbols.get(currency, "")
    cost = _amount(form, "cost", symbol, errors)
    value = _amount(form, "value", symbol, errors)
    day = _day(form, errors)
    remarks = _remarks(form, editing.remarks if editing else None, errors)
    if errors:
        return None, errors
    if editing:
        new_amount = (cost, value) != (cents(editing.cost), cents(editing.value))
        day = _dated(form, day, new_amount=new_amount)
    return UnlistedFund(None, name, currency, cost, value, remarks, day, kind), errors


def _listed_as(name: str) -> str | None:
    """The listed account a typed name means, whatever its case, its spaces and a
    "CPF " in front.
    """

    def key(text: str) -> str:
        return "".join(text.casefold().removeprefix("cpf ").split())

    return next((a for a in ACCOUNTS if key(a) == key(name)), None)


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
        # The name an imported balance has already may be kept.
        kept = old is not None and account.casefold() == old.casefold()
        listed = _listed_as(account)
        if not account:
            errors[field] = _NO_NAME
        elif len(account) > limit:
            errors[field] = f"At most {limit} characters"
        elif kept:
            pass
        elif account.casefold() == OTHER.casefold():
            errors[field] = "Enter the account's name."
        elif listed:
            taken = other_assets.account_taken(
                conn, listed, editing.id if editing else None
            )
            errors[field] = (
                _ACCOUNT_TAKEN if taken else f"Choose {listed} from the list."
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
    if editing:
        day = _dated(form, day, new_amount=amount != cents(editing.amount))
    return RetirementBalance(None, account, amount, remarks, day), errors


def _field(amount: Decimal) -> str:
    # Saved as it stands, a finer amount is stored as it is shown here.
    return plain(cents(amount) if finer_than_cents(amount) else amount)


def fund_fields(fund: UnlistedFund) -> dict[str, str]:
    """A saved fund as the form's fields.

    ``as_of_was`` goes back with the form, to tell a date the owner has changed
    from one left as it was.
    """
    return {
        "name": fund.name,
        "kind": fund.kind,
        "currency": fund.currency,
        "cost": _field(fund.cost),
        "value": _field(fund.value),
        "as_of": fund.as_of.isoformat(),
        "as_of_was": fund.as_of.isoformat(),
        "remarks": fund.remarks or "",
    }


def balance_fields(balance: RetirementBalance) -> dict[str, str]:
    listed = balance.account in ACCOUNTS
    return {
        "account": balance.account if listed else OTHER,
        "account_name": "" if listed else balance.account,
        "amount": _field(balance.amount),
        "as_of": balance.as_of.isoformat(),
        "as_of_was": balance.as_of.isoformat(),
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


def namesakes(conn: sqlite3.Connection, item: UnlistedFund | RetirementBalance) -> int:
    """How many other rows have this one's name or account, whatever its case."""
    if isinstance(item, UnlistedFund):
        others = [(f.id, f.name) for f in other_assets.funds(conn)]
        name = item.name
    else:
        others = [(b.id, b.account) for b in other_assets.balances(conn)]
        name = item.account
    wanted = name.casefold()
    return sum(n.casefold() == wanted and i != item.id for i, n in others)


def _named(conn: sqlite3.Connection, item: UnlistedFund | RetirementBalance) -> int:
    """All the rows with this name or account, while the item is not stored."""
    return namesakes(conn, replace(item, id=None))


def put_fund_back(
    conn: sqlite3.Connection, stored: Mapping[str, Any], twins: int
) -> str | None:
    """Store a removed fund again, with its id unless another has taken it.

    ``twins`` is how many others had its name when it was removed, as an import's
    may. If there are more by now, nothing is written and why is returned.
    """
    fund = UnlistedFund(
        **{
            **stored,
            "cost": Decimal(stored["cost"]),
            "value": Decimal(stored["value"]),
            "as_of": date.fromisoformat(stored["as_of"]),
        }
    )
    if fund.currency not in markets.symbols_by_currency(conn):
        return f"Cannot undo: no market has {fund.currency} any more."
    if _named(conn, fund) > twins:
        return f"Not restored: a holding named {fund.name} already exists."
    if fund.id is not None and other_assets.get_fund(conn, fund.id):
        fund = replace(fund, id=None)
    other_assets.add_fund(conn, fund)
    return None


def put_balance_back(
    conn: sqlite3.Connection, stored: Mapping[str, Any], twins: int
) -> str | None:
    """As ``put_fund_back``, for a balance and its account."""
    balance = RetirementBalance(
        **{
            **stored,
            "amount": Decimal(stored["amount"]),
            "as_of": date.fromisoformat(stored["as_of"]),
        }
    )
    if _named(conn, balance) > twins:
        return f"Not restored: {balance.account} already has a balance."
    if balance.id is not None and other_assets.get_balance(conn, balance.id):
        balance = replace(balance, id=None)
    # It may be one of two an import gave the account.
    other_assets.add_balance(conn, balance, allow_duplicate=True)
    return None
