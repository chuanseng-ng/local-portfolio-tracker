"""The rest of the invented portfolio: its cash, what it holds outside the
market, and a year and a month of history.

Called by ``demo.seed`` once the listed holdings are in, inside its
transaction.
"""

from __future__ import annotations

import random
import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from domain.cash import CashEntry, balance, cents, trade_entries
from domain.conversion import rate_book
from domain.earned import events, in_base
from domain.holdings import load_market, rate_to_base, rates_to_base
from domain.ledger import Txn, compute_position
from domain.net_worth import converted
from domain.snapshot import write_snapshot
from repository import cash_entries, markets, other_assets, snapshots, transactions
from routes.portfolio import trade_total

# The days of history before the latest one: about thirteen months.
_DAYS_BEFORE = 396
# How many of the latest trades of each sort the cash ledger has a record of.
_LINKED = {"Buy": 3, "Sell": 2, "Div": 4}
# Money that moved without a trade: (date, flow, sub-flow, S$, remarks).
_LOOSE_CASH = (
    (date(2025, 11, 3), "Inflow", "Money Injection", "8000.00", "Year-end savings"),
    (date(2026, 6, 30), "Inflow", "Interest Income", "38.40", "Savings interest"),
    (date(2026, 9, 15), "Outflow", "Money Withdrawal", "2500.00", "Holiday"),
)
_ZERO = Decimal(0)
# A Friday before the first transaction, and where each invented rate begins and
# ends, in S$.
_FIRST_RATE = date(2021, 12, 31)
_RATE_ENDS = {
    "USD-SGD": (Decimal("1.3600"), Decimal("1.3000")),
    "GBP-SGD": (Decimal("1.2200"), Decimal("1.3000")),
}


def past_rates(pair: str, today: date) -> dict[date, Decimal]:
    """An invented rate for each week before ``today``, from before the first
    transaction, wandering to where today's rate is."""
    rng = random.Random(pair)  # noqa: S311 - invented data, not a secret
    start, end = _RATE_ENDS[pair]
    weeks = (today - _FIRST_RATE).days // 7
    found = {}
    for week in range(weeks + 1):
        day = _FIRST_RATE + timedelta(weeks=week)
        if day >= today:
            break
        along = start + (end - start) * week / max(weeks, 1)
        found[day] = along + Decimal(rng.randint(-120, 120)) / 10000
    return found


def add(conn: sqlite3.Connection, today: date) -> None:
    """Add the extras to a database that has just been given the holdings.

    The history comes last: its latest row is worked out from all the rest.
    """
    _add_cash(conn, today)
    _add_other_assets(conn, today)
    _add_history(conn, today)


def _add_cash(conn: sqlite3.Connection, today: date) -> None:
    for day, flow, sub_flow, amount, remarks in _LOOSE_CASH:
        cash_entries.add(
            conn,
            CashEntry(None, day, flow, sub_flow, Decimal(amount), remarks=remarks),
        )
    currencies = {m.code: m.currency for m in markets.list_markets(conn)}
    newest_first = transactions.list_filtered(conn, limit=-1)
    chosen = [
        row
        for kind, count in _LINKED.items()
        for row in [r for r in newest_first if r.type == kind and r.date <= today][
            :count
        ]
    ]
    for row in sorted(chosen, key=lambda r: (r.date, r.id or 0)):
        found = rate_to_base(conn, currencies[row.market_code])
        assert found  # noqa: S101 - the seed has every rate
        assert row.id is not None  # noqa: S101 - it was read from the database
        for entry in trade_entries(
            row.type,
            trade_total(row),
            found[0],
            True,  # a buy is paid with new money, so what was put in grows
            date=row.date,
            asset=row.instrument_name,
            transaction_id=row.id,
        ):
            cash_entries.add(conn, entry)


def _add_other_assets(conn: sqlite3.Connection, today: date) -> None:
    for name, kind, currency, cost, value, age in (
        ("Saltmarsh Fixed Deposit", "fixed_deposit", "SGD", "10000", "10265", 12),
        ("Copperfield Private Shares", "private_shares", "USD", "3000", "3600", 40),
    ):
        other_assets.add_fund(
            conn,
            other_assets.UnlistedFund(
                None,
                name,
                currency,
                Decimal(cost),
                Decimal(value),
                None,
                today - timedelta(days=age),
                kind,
            ),
        )
    other_assets.add_balance(
        conn,
        other_assets.RetirementBalance(
            None, "SRS", Decimal("15300.00"), None, today - timedelta(days=25)
        ),
    )


@dataclass(frozen=True)
class _Ledger:
    """One instrument's transactions and what its currency is worth in S$."""

    history: list[Txn]
    currency: str
    rate: Decimal  # the latest
    priced: bool  # only a priced holding is in cost and value


def _ledgers(conn: sqlite3.Connection, today: date) -> list[_Ledger]:
    found = []
    for market in markets.list_markets(conn):
        holdings = load_market(conn, market.code, today)
        if not holdings:
            continue
        rate = rate_to_base(conn, market.currency)
        assert rate  # noqa: S101 - the seed has every rate
        found += [
            _Ledger(
                transactions.list_for_instrument(conn, holding.instrument.id),
                market.currency,
                rate[0],
                holding.valuation.market_value is not None,
            )
            for holding in holdings
        ]
    return found


def _add_history(conn: sqlite3.Connection, today: date) -> None:
    """A row for each day to ``today``.

    The latest is the one the daily job would write. Each earlier one has the
    cost, cash, realised gain and dividends its own day's ledgers come to; only
    the prices are made up, as a gain on the listed holdings that wanders back
    from today's.
    """
    missing = write_snapshot(conn, today)
    assert not missing  # noqa: S101 - the seed has every rate
    latest = conn.execute(
        "SELECT * FROM snapshots WHERE date = ?", (today.isoformat(),)
    ).fetchone()
    ledgers = _ledgers(conn, today)
    book = rate_book(conn, {ledger.currency for ledger in ledgers})
    entries = cash_entries.page(conn, -1, 0)
    funds = other_assets.funds(conn)
    found = rates_to_base(conn, {fund.currency for fund in funds})
    rates = {currency: rate for currency, (rate, _) in found.items()}
    others_cost, others_value = _ZERO, _ZERO
    for fund in funds:
        made = converted(fund, rates)
        assert made  # noqa: S101 - the seed has every rate
        others_cost += made[0].cost
        others_value += made[0].value
    others_gain = others_value - others_cost

    def listed_cost(day: date) -> tuple[Decimal, Decimal, Decimal]:
        """Cost, realised gain and dividends collected by the end of ``day``."""
        cost, realised, dividends = _ZERO, _ZERO, _ZERO
        for ledger in ledgers:
            so_far = [t for t in ledger.history if t.date <= day]
            if ledger.priced:
                cost += compute_position(so_far).cost * ledger.rate
            made, paid, _ = in_base(events(so_far), ledger.currency, book)
            realised += made
            dividends += paid
        return cents(cost), cents(realised), cents(dividends)

    cost_now = listed_cost(today)[0]
    expected_now = Decimal(latest["expected_annual_dividends"])
    ratio = (Decimal(latest["unrealised"]) - others_gain) / cost_now
    # The same walk back from whatever day is today.
    rng = random.Random(11)  # noqa: S311 - invented data, not a secret
    for back in range(1, _DAYS_BEFORE + 1):
        day = today - timedelta(days=back)
        # Backwards, so a lean towards falling is a rise over the year.
        ratio -= Decimal(rng.randint(-42, 48)) / 10000
        listed, realised, dividends = listed_cost(day)
        cash = cents(balance(e for e in entries if e.date <= day))
        cost = listed + others_cost + cash
        unrealised = cents(listed * ratio) + others_gain
        snapshots.save(
            conn,
            day,
            cost=cost,
            value=cost + unrealised,
            cash=cash,
            unrealised=unrealised,
            realised=realised,
            dividends_collected=dividends,
            expected_annual_dividends=cents(expected_now * listed / cost_now),
        )
