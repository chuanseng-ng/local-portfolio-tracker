"""Unlisted funds and retirement balances in the database. All figures invented."""

import sqlite3
from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from importer.model import Retirement, Unlisted
from repository import imports, other_assets
from repository.other_assets import DuplicateAccount, RetirementBalance, UnlistedFund

D = Decimal
DAY = date(2026, 12, 30)


def fund(name: str = "Harbour Growth Fund", **fields: object) -> UnlistedFund:
    made = UnlistedFund(None, name, "SGD", D("100.00"), D("120.50"), None, DAY)
    return replace(made, **fields)  # type: ignore[arg-type]


def balance(account: str = "Ordinary", amount: str = "5000.00") -> RetirementBalance:
    return RetirementBalance(None, account, D(amount), None, DAY)


def test_a_fund_comes_back_as_it_went_in(conn: sqlite3.Connection) -> None:
    made = fund(currency="USD", remarks="units held by the bank")
    number = other_assets.add_fund(conn, made)
    assert other_assets.get_fund(conn, number) == replace(made, id=number)

    changed = replace(made, id=number, value=D("99.00"), as_of=date(2027, 1, 1))
    other_assets.update_fund(conn, changed)
    assert other_assets.funds(conn) == [changed]

    other_assets.delete_fund(conn, number)
    assert other_assets.get_fund(conn, number) is None
    assert other_assets.funds(conn) == []


def test_a_balance_comes_back_as_it_went_in(conn: sqlite3.Connection) -> None:
    made = replace(balance(), remarks="top-up in January")
    number = other_assets.add_balance(conn, made)
    assert other_assets.get_balance(conn, number) == replace(made, id=number)

    changed = replace(made, id=number, amount=D("6000.00"))
    other_assets.update_balance(conn, changed)
    assert other_assets.balances(conn) == [changed]

    other_assets.delete_balance(conn, number)
    assert other_assets.get_balance(conn, number) is None


def test_a_row_put_back_keeps_its_id(conn: sqlite3.Connection) -> None:
    number = other_assets.add_fund(conn, fund())
    kept = other_assets.get_fund(conn, number)
    assert kept
    other_assets.delete_fund(conn, number)
    assert other_assets.add_fund(conn, kept) == number


def test_changing_a_row_that_is_gone_is_an_error(conn: sqlite3.Connection) -> None:
    with pytest.raises(LookupError):
        other_assets.update_fund(conn, fund(id=9))
    with pytest.raises(LookupError):
        other_assets.update_balance(conn, replace(balance(), id=9))


def test_funds_are_by_name(conn: sqlite3.Connection) -> None:
    for name in ("maple Note", "Lantern Income Plan", "Harbour Growth Fund"):
        other_assets.add_fund(conn, fund(name))
    assert [item.name for item in other_assets.funds(conn)] == [
        "Harbour Growth Fund",
        "Lantern Income Plan",
        "maple Note",
    ]


def test_balances_are_in_the_accounts_order_then_by_name(
    conn: sqlite3.Connection,
) -> None:
    for account in (
        "Zebra Pot",
        "SRS",
        "Medisave",
        "acorn pot",
        "Ordinary",
        "Retirement",
        "Special",
        "OA - Invest",
    ):
        other_assets.add_balance(conn, balance(account))
    assert [item.account for item in other_assets.balances(conn)] == [
        *other_assets.ACCOUNTS,
        "acorn pot",
        "Zebra Pot",
    ]


def test_a_second_balance_for_an_account_is_refused(conn: sqlite3.Connection) -> None:
    other_assets.add_balance(conn, balance("Ordinary"))
    with pytest.raises(DuplicateAccount):
        other_assets.add_balance(conn, balance("ORDINARY"))
    special = other_assets.add_balance(conn, balance("Special"))
    with pytest.raises(DuplicateAccount):
        other_assets.update_balance(conn, replace(balance("ordinary"), id=special))
    assert [item.account for item in other_assets.balances(conn)] == [
        "Ordinary",
        "Special",
    ]


def test_imported_duplicates_stay_and_can_be_changed(
    conn: sqlite3.Connection,
) -> None:
    for amount in ("1.00", "2.00"):
        imports.add_retirement(conn, Retirement("Ordinary", D(amount), None), DAY)
    first, second = other_assets.balances(conn)
    assert [first.amount, second.amount] == [D("1.00"), D("2.00")]
    other_assets.update_balance(conn, replace(second, amount=D("3.00")))
    assert other_assets.get_balance(conn, second.id or 0) == replace(
        second, amount=D("3.00")
    )


def test_an_imported_fund_is_in_singapore_dollars(conn: sqlite3.Connection) -> None:
    item = Unlisted("Lantern Income Plan", D("10"), D("12"))
    imports.add_unlisted(conn, item, DAY)
    [found] = other_assets.funds(conn)
    assert (found.currency, found.cost, found.value, found.remarks, found.as_of) == (
        "SGD",
        D(10),
        D(12),
        None,
        DAY,
    )


def test_a_row_from_before_the_migration_reads_as_singapore_dollars(
    conn: sqlite3.Connection,
) -> None:
    conn.execute(
        "INSERT INTO manual_holdings (name, cost, current_value, as_of_date) "
        "VALUES ('Maple Note', '1', '2', '2024-01-01')"
    )
    [found] = other_assets.funds(conn)
    assert (found.currency, found.remarks) == ("SGD", None)
