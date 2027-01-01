"""Storing cash entries. All figures here are invented."""

import sqlite3
from dataclasses import replace
from datetime import date
from decimal import Decimal

from domain.cash import CashEntry, with_running
from domain.ledger import Txn
from repository import cash_entries, instruments, transactions

D = Decimal


def entry(
    amount: str,
    day: str = "2024-03-01",
    flow: str = "Inflow",
    *,
    link_role: str | None = None,
    transaction_id: int | None = None,
) -> CashEntry:
    sub_flow = "Money Injection" if flow == "Inflow" else "Purchase of Asset"
    return CashEntry(
        None,
        date.fromisoformat(day),
        flow,
        sub_flow,
        D(amount),
        transaction_id=transaction_id,
        link_role=link_role,
    )


def a_trade(conn: sqlite3.Connection) -> int:
    instrument = instruments.create(
        conn, name="Orchid Bank", market_code="SGD", category="Growth"
    )
    txn = Txn(None, date(2024, 3, 1), "Buy", D(1), D(5), D(0), None)
    return transactions.insert(conn, instrument, txn, None)


def test_an_entry_round_trips(conn: sqlite3.Connection) -> None:
    sent = replace(
        entry("12.30"),
        related_asset="Northwind Tech",
        conversion_ratio=D("1.35"),
        remarks="opening",
    )
    number = cash_entries.add(conn, sent)
    assert cash_entries.get(conn, number) == replace(sent, id=number)
    changed = replace(sent, id=number, amount=D("1.00"), flow="Outflow", remarks=None)
    cash_entries.update(conn, changed)
    assert cash_entries.get(conn, number) == changed
    cash_entries.delete(conn, number)
    assert cash_entries.get(conn, number) is None
    assert cash_entries.count(conn) == 0


def test_a_given_id_is_used_again(conn: sqlite3.Connection) -> None:
    number = cash_entries.add(conn, replace(entry("1"), id=40))
    assert number == 40


def test_pages_are_newest_first_by_date_then_id(conn: sqlite3.Connection) -> None:
    for amount, day in [("1", "2024-03-02"), ("2", "2024-03-01"), ("3", "2024-03-02")]:
        cash_entries.add(conn, entry(amount, day))
    assert [e.amount for e in cash_entries.page(conn, 10, 0)] == [D(3), D(1), D(2)]
    assert [e.amount for e in cash_entries.page(conn, 1, 1)] == [D(1)]
    assert cash_entries.count(conn) == 3


def test_the_balance_is_summed_as_decimal(conn: sqlite3.Connection) -> None:
    assert cash_entries.balance(conn) == D(0)
    cash_entries.add(conn, entry("0.1"))
    cash_entries.add(conn, entry("0.2"))
    assert str(cash_entries.balance(conn)) == "0.3"
    cash_entries.add(conn, entry("1", flow="Outflow"))
    assert cash_entries.balance(conn) == D("-0.7")


def test_the_total_carries_across_pages(conn: sqlite3.Connection) -> None:
    # Added out of date order, with several on the date the pages split on.
    days = ["2024-03-03", "2024-03-01", "2024-03-02", "2024-03-02", "2024-03-02"]
    for number, day in enumerate(days, 1):
        flow = "Outflow" if number % 3 == 0 else "Inflow"
        cash_entries.add(conn, entry(str(number * 10), day, flow))
    everything = cash_entries.page(conn, -1, 0)[::-1]
    whole = with_running(everything)
    for offset in (0, 2, 4):
        shown = cash_entries.page(conn, 2, offset)[::-1]
        oldest = shown[0]
        assert oldest.id
        opening = cash_entries.balance_before(conn, oldest.date, oldest.id)
        found = with_running(shown, opening)
        assert found == [pair for pair in whole if pair[0] in shown]


def test_a_trades_entries_are_replaced(conn: sqlite3.Connection) -> None:
    trade = a_trade(conn)
    loose = cash_entries.add(conn, entry("7"))
    first = [
        entry("5", flow="Outflow", link_role="trade"),
        entry("5", link_role="injection"),
    ]
    cash_entries.replace_for_transaction(conn, trade, first)
    made = cash_entries.for_transaction(conn, trade)
    assert [(e.link_role, e.transaction_id) for e in made] == [
        ("trade", trade),
        ("injection", trade),
    ]
    # Another entry on the day, typed after the trade's.
    later = cash_entries.add(conn, entry("9"))

    cash_entries.replace_for_transaction(
        conn, trade, [entry("6", flow="Outflow", link_role="trade")]
    )

    [kept] = cash_entries.for_transaction(conn, trade)
    # It keeps its place among the day's entries, so the totals do not move about.
    assert (kept.id, kept.amount) == (made[0].id, D(6))
    assert {e.id for e in cash_entries.page(conn, -1, 0)} == {kept.id, loose, later}

    cash_entries.replace_for_transaction(conn, trade, [])
    assert cash_entries.for_transaction(conn, trade) == []


def test_deleting_the_trade_removes_its_entries(conn: sqlite3.Connection) -> None:
    trade = a_trade(conn)
    cash_entries.replace_for_transaction(
        conn, trade, [entry("5", link_role="trade", flow="Outflow")]
    )
    transactions.delete(conn, trade)
    assert cash_entries.count(conn) == 0
