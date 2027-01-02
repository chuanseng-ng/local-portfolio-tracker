"""Other holdings, CPF and SRS balances. Writes are left for the caller to commit.

An "other holding" was once only ever an unlisted fund, and the table and the
names here still say fund.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

# The order the accounts are listed in; any other comes after, by name.
ACCOUNTS = ("Ordinary", "OA - Invest", "Special", "Medisave", "Retirement", "SRS")
# What an other holding may be, with its label, in the order they are listed.
KINDS = {
    "fund": "Fund",
    "private_shares": "Private shares",
    "property": "Property",
    "fixed_deposit": "Fixed deposit",
    "insurance": "Insurance policy",
    "crypto": "Crypto",
    "other": "Other",
}


class DuplicateAccount(ValueError):
    """The account has a balance already."""


@dataclass(frozen=True)
class UnlistedFund:
    id: int | None
    name: str
    currency: str
    cost: Decimal  # in ``currency``, as is ``value``
    value: Decimal
    remarks: str | None
    as_of: date
    kind: str = "fund"  # one of ``KINDS``


@dataclass(frozen=True)
class RetirementBalance:
    id: int | None
    account: str
    amount: Decimal  # S$
    remarks: str | None
    as_of: date


def _fund(row: sqlite3.Row) -> UnlistedFund:
    return UnlistedFund(
        id=row["id"],
        name=row["name"],
        currency=row["currency"],
        cost=Decimal(row["cost"]),
        value=Decimal(row["current_value"]),
        remarks=row["remarks"],
        as_of=date.fromisoformat(row["as_of_date"]),
        kind=row["kind"],
    )


def _balance(row: sqlite3.Row) -> RetirementBalance:
    return RetirementBalance(
        id=row["id"],
        account=row["account"],
        amount=Decimal(row["amount"]),
        remarks=row["remarks"],
        as_of=date.fromisoformat(row["as_of_date"]),
    )


def _fund_values(fund: UnlistedFund) -> tuple[str | None, ...]:
    return (
        fund.name,
        fund.currency,
        str(fund.cost),
        str(fund.value),
        fund.remarks,
        fund.as_of.isoformat(),
        fund.kind,
    )


def _balance_values(balance: RetirementBalance) -> tuple[str | None, ...]:
    return (
        balance.account,
        str(balance.amount),
        balance.remarks,
        balance.as_of.isoformat(),
    )


def funds(conn: sqlite3.Connection) -> list[UnlistedFund]:
    """By name."""
    rows = conn.execute("SELECT * FROM manual_holdings")
    return sorted(
        (_fund(row) for row in rows), key=lambda f: (f.name.casefold(), f.id or 0)
    )


def get_fund(conn: sqlite3.Connection, id: int) -> UnlistedFund | None:
    row = conn.execute("SELECT * FROM manual_holdings WHERE id = ?", (id,)).fetchone()
    return _fund(row) if row else None


def fund_name_taken(
    conn: sqlite3.Connection, name: str, except_id: int | None = None
) -> bool:
    """Whether another fund has this name, whatever its case."""
    wanted = name.casefold()
    return any(f.name.casefold() == wanted and f.id != except_id for f in funds(conn))


def add_fund(conn: sqlite3.Connection, fund: UnlistedFund) -> int:
    """Add a fund and return its id.

    One that already has an id is being put back, and gets that id again; it
    must be free.
    """
    cursor = conn.execute(
        # A NULL id makes SQLite choose one.
        "INSERT INTO manual_holdings (id, name, currency, cost, current_value, "
        "remarks, as_of_date, kind) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (fund.id, *_fund_values(fund)),
    )
    assert cursor.lastrowid is not None  # noqa: S101 - always set by an INSERT
    return cursor.lastrowid


def update_fund(conn: sqlite3.Connection, fund: UnlistedFund) -> None:
    cursor = conn.execute(
        "UPDATE manual_holdings SET name = ?, currency = ?, cost = ?, "
        "current_value = ?, remarks = ?, as_of_date = ?, kind = ? WHERE id = ?",
        (*_fund_values(fund), fund.id),
    )
    if not cursor.rowcount:
        raise LookupError(f"No other holding {fund.id}")


def delete_fund(conn: sqlite3.Connection, id: int) -> None:
    conn.execute("DELETE FROM manual_holdings WHERE id = ?", (id,))


def _order(balance: RetirementBalance) -> tuple[int, str, int]:
    name = balance.account.casefold()
    places = [account.casefold() for account in ACCOUNTS]
    place = places.index(name) if name in places else len(places)
    return place, name, balance.id or 0


def balances(conn: sqlite3.Connection) -> list[RetirementBalance]:
    """In the order of ``ACCOUNTS``, then any others by name."""
    rows = conn.execute("SELECT * FROM retirement_balances")
    return sorted((_balance(row) for row in rows), key=_order)


def get_balance(conn: sqlite3.Connection, id: int) -> RetirementBalance | None:
    row = conn.execute(
        "SELECT * FROM retirement_balances WHERE id = ?", (id,)
    ).fetchone()
    return _balance(row) if row else None


def account_taken(
    conn: sqlite3.Connection, account: str, except_id: int | None = None
) -> bool:
    """Whether another balance is of this account, whatever its case."""
    wanted = account.casefold()
    return any(
        b.account.casefold() == wanted and b.id != except_id for b in balances(conn)
    )


def add_balance(
    conn: sqlite3.Connection,
    balance: RetirementBalance,
    *,
    allow_duplicate: bool = False,
) -> int:
    """Add a balance and return its id, as ``add_fund`` does.

    A second balance for an account is refused, unless it is one that was there
    already: an import's, or one being put back.
    """
    if not allow_duplicate and account_taken(conn, balance.account):
        raise DuplicateAccount(balance.account)
    cursor = conn.execute(
        "INSERT INTO retirement_balances (id, account, amount, remarks, as_of_date) "
        "VALUES (?, ?, ?, ?, ?)",
        (balance.id, *_balance_values(balance)),
    )
    assert cursor.lastrowid is not None  # noqa: S101 - always set by an INSERT
    return cursor.lastrowid


def update_balance(conn: sqlite3.Connection, balance: RetirementBalance) -> None:
    """Change a balance; it may not be moved to an account that has one.

    One of two imported balances of an account can still be changed in place.
    """
    stored = None if balance.id is None else get_balance(conn, balance.id)
    if stored is None:
        raise LookupError(f"No retirement balance {balance.id}")
    moved = stored.account.casefold() != balance.account.casefold()
    if moved and account_taken(conn, balance.account, balance.id):
        raise DuplicateAccount(balance.account)
    conn.execute(
        "UPDATE retirement_balances SET account = ?, amount = ?, remarks = ?, "
        "as_of_date = ? WHERE id = ?",
        (*_balance_values(balance), balance.id),
    )


def delete_balance(conn: sqlite3.Connection, id: int) -> None:
    conn.execute("DELETE FROM retirement_balances WHERE id = ?", (id,))
