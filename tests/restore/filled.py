"""A database with something awkward in every table that a restore writes.
Every name and figure is invented."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from setup.db import connect, migrate

NOW = datetime(2027, 1, 2, 9, 30, 5, tzinfo=ZoneInfo("Asia/Singapore"))

# Text that a CSV file or a spreadsheet would not hand back as it was.
AWKWARD_TEXTS = (
    "=1+1",
    "'=1+1",
    "+65 6000 0000",
    "-minus",
    "@home",
    "'quoted",
    "",
    "two\rlines",
    "three\r\nlines",
    "tab\there",
    "nul\x00inside",
    "Ünïcödé 投資 🌱",
)


def put(conn: sqlite3.Connection, table: str, **values: object) -> None:
    columns = ", ".join(values)
    marks = ", ".join("?" * len(values))
    conn.execute(
        f"INSERT INTO {table} ({columns}) VALUES ({marks})",  # noqa: S608
        tuple(values.values()),
    )


def fill(conn: sqlite3.Connection) -> None:
    put(
        conn,
        "instruments",
        id=3,
        name="=Orchid Bank 投資",
        market_code="SGD",
        category="Dividend",
        sector="",
        ticker="ORCB.DEMO",
        annual_dividend_per_unit="1.4400",
        dividend_date="2026-11-03",
        ticker_checked=1,
        ticker_currency="SGD",
        feed_dividend="1.5",
        feed_dividend_date="2026-10-01",
        feed_dividend_count=2,
        feed_dividend_checked="2026-12-31",
    )
    put(
        conn,
        "instruments",
        id=5,
        name="Albion Call Option",
        market_code="GBP",
        category="Growth",
        archived=1,
        expired_on="2026-06-30",
        last_fetch_failed_on="2026-06-29",
    )
    put(
        conn,
        "instruments",
        id=9,
        name="@Harbour Private Shares",
        market_code="TWD",
        category="Cold Storage",
        manual_price="0.00000001",
        manual_price_date="2026-12-01",
        unlisted=1,
    )

    txn = {"fees": "0", "created_at": "2024-02-01 03:04:05"}
    put(
        conn,
        "transactions",
        id=4,
        date="2024-01-02",
        type="Buy",
        instrument_id=3,
        units="123456789012.12345678",
        price="999999999999.999999",
        remarks="",
        **txn,
    )
    put(
        conn,
        "transactions",
        id=7,
        date="2024-03-02",
        type="Split",
        instrument_id=3,
        units="0",
        price="0",
        split_ratio="1.5",
        split_new="3",
        split_old="2",
        **txn,
    )
    put(
        conn,
        "transactions",
        id=8,
        date="2024-04-02",
        type="Div",
        instrument_id=3,
        units="100",
        price="0E-8",
        remarks="'=not a formula",
        **txn,
    )
    put(
        conn,
        "transactions",
        id=11,
        date="2024-05-02",
        type="Buy",
        instrument_id=5,
        units="0.00000001",
        price="33.33333333333333333333333333",
        **txn,
    )
    put(
        conn,
        "transactions",
        id=12,
        date="2026-06-30",
        type="Sell",
        instrument_id=5,
        units="0.00000001",
        price="0",
        closing="expiry",
        **txn,
    )
    # An entry that was deleted: its id is never used again.
    put(
        conn,
        "transactions",
        id=20,
        date="2024-01-02",
        type="Buy",
        instrument_id=9,
        units="1",
        price="1",
        **txn,
    )
    conn.execute("DELETE FROM transactions WHERE id = 20")

    cash = {"date": "2024-01-02", "flow": "Outflow", "sub_flow": "Purchase of Asset"}
    put(
        conn,
        "cash_entries",
        id=2,
        amount="100.00",
        related_asset="=Orchid Bank 投資",
        conversion_ratio="1",
        transaction_id=4,
        link_role="trade",
        **cash,
    )
    for number, text in enumerate(AWKWARD_TEXTS, 10):
        put(
            conn,
            "cash_entries",
            id=number,
            amount="-0.00",
            remarks=text,
            related_asset=None if number % 2 else "",
            **cash,
        )

    put(
        conn,
        "manual_holdings",
        id=6,
        name="-Loft",
        kind="property",
        currency="USD",
        cost="999999999999.99",
        current_value="0",
        as_of_date="2026-01-31",
        remarks="",
    )
    put(
        conn,
        "retirement_balances",
        id=4,
        account="SRS",
        amount="0.10",
        remarks=None,
        as_of_date="2026-01-31",
    )
    put(
        conn,
        "retirement_balances",
        id=5,
        account="Ordinary",
        amount="1E+3",
        remarks="+",
        as_of_date="2026-01-31",
    )
    row = {
        "cost": "1234567890123456.789012345678",
        "value": "0.00",
        "cash": "-4500.25",
        "unrealised": "-1234567890123456.789012345678",
        "realised": "-3.333333333333333333333333333E-7",
        "dividends_collected": "1E-26",
        "expected_annual_dividends": "0",
    }
    put(conn, "snapshots", date="2026-12-30", scope="holdings", **row)
    put(conn, "snapshots", date="2026-12-31", scope="all", **row)
    put(conn, "snapshot_skips", date="2027-01-01", currencies="TWD,USD")
    put(
        conn,
        "prices",
        instrument_id=3,
        date="2026-12-31",
        price="41.200",
        source="feed",
    )
    put(
        conn,
        "prices",
        instrument_id=3,
        date="2026-12-30",
        price="40",
        source="manual",
    )
    put(conn, "fx_rates", pair="USD-SGD", date="2026-12-31", rate="1.300000")
    put(conn, "fx_rates", pair="TWD-SGD", date="2026-12-31", rate="0.041")

    change = {
        "sheet": "Transactions",
        "row": 7,
        "name": "=Orchid Bank 投資",
        "kind": "sell_reduced",
        "message": "Sold what was held.",
    }
    put(
        conn,
        "import_runs",
        id=2,
        imported_at="2026-01-02T10:00:00+08:00",
        file_name="=portfolio.xlsx",
        counts=json.dumps({"instruments": 3, "skipped_rows": {"Cash": 2}}),
        formulas=json.dumps([{"sheet": "Ref", "cell": "B1", "formula": "=X()"}]),
        adjustments=json.dumps([change]),
    )
    put(
        conn,
        "import_runs",
        id=3,
        imported_at="2026-02-02T10:00:00+08:00",
        file_name="nothing-changed.xlsx",
        counts="{}",
        formulas="[]",
        adjustments="[]",
    )
    figure = {"run_id": 2, "sheet": "Transactions"}
    # Out of any key's order: the report goes by the order they were written in.
    put(
        conn,
        "import_sheet_figures",
        kind="transaction",
        instrument_id=3,
        transaction_id=8,
        row=9,
        units="10",
        **figure,
    )
    put(
        conn,
        "import_sheet_figures",
        kind="instrument",
        instrument_id=3,
        transaction_id=None,
        row=2,
        cost="-0",
        realised=None,
        dividends="12.50",
        **figure,
    )
    # Of an instrument and an entry that have since been removed.
    put(
        conn,
        "import_sheet_figures",
        kind="transaction",
        instrument_id=404,
        transaction_id=405,
        row=3,
        **figure,
    )
    conn.commit()


def make(path: Path) -> None:
    """A migrated database at ``path``, filled."""
    with closing(connect(path)) as conn:
        migrate(conn)
        fill(conn)


def empty(path: Path) -> None:
    with closing(connect(path)) as conn:
        migrate(conn)
