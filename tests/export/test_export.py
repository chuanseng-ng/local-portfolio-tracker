"""The export: every cell of a small invented database, in both formats."""

import csv
import io
import sqlite3
import tempfile
import zipfile
from collections.abc import Iterator
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from openpyxl import load_workbook
from openpyxl.worksheet.worksheet import Worksheet

from export.archive import to_zip
from export.service import EXCLUDED_TABLES, TABLES, collect
from export.workbook import to_xlsx
from setup.db import connect, migrate

NOW = datetime(2027, 1, 2, 9, 30, 5, tzinfo=ZoneInfo("Asia/Singapore"))


@dataclass(frozen=True)
class N:
    """A stored amount that the workbook holds as a number."""

    text: str


@dataclass(frozen=True)
class D:
    """A stored ISO date."""

    text: str


Cell = N | D | str | int | None


def in_xlsx(cell: Cell) -> object:
    if isinstance(cell, N):
        number = Decimal(cell.text)
        return int(number) if number == number.to_integral_value() else float(number)
    if isinstance(cell, D):
        return datetime.fromisoformat(cell.text)
    return cell


def in_csv(cell: Cell) -> str:
    if isinstance(cell, N | D):
        return cell.text
    return "" if cell is None else str(cell)


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    with closing(connect(tmp_path / "portfolio.db")) as conn:
        migrate(conn)
        yield conn


def put(conn: sqlite3.Connection, table: str, **values: object) -> None:
    columns = ", ".join(values)
    marks = ", ".join("?" * len(values))
    conn.execute(
        f"INSERT INTO {table} ({columns}) VALUES ({marks})",  # noqa: S608
        tuple(values.values()),
    )
    conn.commit()


def fill(conn: sqlite3.Connection) -> None:
    put(
        conn,
        "instruments",
        id=1,
        name="Orchid Bank",
        market_code="SGD",
        category="Dividend",
        sector="Financials",
        ticker="ORCB.DEMO",
        annual_dividend_per_unit="1.44",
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
        id=2,
        name="Northwind Tech",
        market_code="USD",
        category="Growth",
        ticker="NWTK.DEMO",
        last_fetch_failed_on="2026-12-30",
        feed_dividend_unit_unknown=1,
    )
    put(
        conn,
        "instruments",
        id=3,
        name="Albion Call Option",
        market_code="GBP",
        category="Growth",
        archived=1,
        expired_on="2026-06-30",
    )
    put(
        conn,
        "instruments",
        id=4,
        name="Harbour Private Shares",
        market_code="TWD",
        category="Cold Storage",
        manual_price="0.00000001",
        manual_price_date="2026-12-01",
        unlisted=1,
    )
    txn = {"fees": "0", "created_at": "2024-02-01 03:04:05"}
    # Entered out of date order: the export puts them in it.
    put(
        conn,
        "transactions",
        id=2,
        date="2024-03-04",
        type="Split",
        instrument_id=2,
        units="0",
        price="0",
        split_ratio="4",
        split_new="4",
        split_old="1",
        **txn,
    )
    put(
        conn,
        "transactions",
        id=1,
        date="2024-01-02",
        type="Buy",
        instrument_id=1,
        units="100",
        price="28.40",
        fees="12.34",
        remarks="first lot",
        created_at="2024-02-01 03:04:05",
    )
    put(
        conn,
        "transactions",
        id=3,
        date="2026-06-30",
        type="Sell",
        instrument_id=3,
        units="5",
        price="0",
        closing="expiry",
        **txn,
    )
    put(
        conn,
        "cash_entries",
        id=2,
        date="2024-01-02",
        flow="Outflow",
        sub_flow="Purchase of Asset",
        amount="2852.34",
        related_asset="Orchid Bank",
        transaction_id=1,
        link_role="trade",
    )
    put(
        conn,
        "cash_entries",
        id=1,
        date="2023-12-29",
        flow="Inflow",
        sub_flow="Money Injection",
        amount="1234567.891234",
        conversion_ratio="1.3",
        remarks="savings",
    )
    put(
        conn,
        "manual_holdings",
        id=1,
        name="Lake House",
        cost="500000",
        current_value="12345678901234567890.12",
        as_of_date="2026-12-31",
        currency="SGD",
        remarks=None,
        kind="property",
    )
    put(
        conn,
        "retirement_balances",
        id=1,
        account="Ordinary",
        amount="-5.5",
        remarks="adjusted",
        as_of_date="2026-12-31",
    )
    for day, value in (("2026-12-31", "110.10"), ("2026-12-30", "0.1")):
        put(
            conn,
            "snapshots",
            date=day,
            cost="100",
            value=value,
            cash="-20.05",
            unrealised="10.10",
            realised="0",
            dividends_collected="3.5",
            expected_annual_dividends="1.25",
        )
    put(conn, "prices", instrument_id=2, date="2026-12-31", price="152", source="feed")
    put(
        conn, "prices", instrument_id=1, date="2026-12-31", price="41.20", source="feed"
    )
    put(
        conn,
        "prices",
        instrument_id=1,
        date="2026-12-30",
        price="41.123456",
        source="manual",
    )
    put(conn, "fx_rates", pair="USD-SGD", date="2026-12-31", rate="1.30")
    put(conn, "fx_rates", pair="GBP-SGD", date="2026-12-31", rate="1.65")


INSTRUMENT = ("Instrument", "Ticker", "Market", "Currency")
ORCHID = ("Orchid Bank", "ORCB.DEMO", "SGD", "SGD")
NORTHWIND = ("Northwind Tech", "NWTK.DEMO", "USD", "USD")
OPTION = ("Albion Call Option", None, "GBP", "USD")
WHEN = "2024-02-01 03:04:05"

# Sheet name, CSV file name, headings, rows.
EXPECTED: list[tuple[str, str, tuple[str, ...], list[tuple[Cell, ...]]]] = [
    (
        "Instruments",
        "instruments.csv",
        (
            "Instrument id",
            "Name",
            "Market",
            "Currency",
            "Category",
            "Sector",
            "Ticker",
            "Your price",
            "Your price dated",
            "Your yearly dividend per unit",
            "Your dividend typed on",
            "Archived",
            "Not listed",
            "Expired on",
            "Ticker checked",
            "Ticker quoted in",
            "Last price fetch failed on",
            "Feed yearly dividend per unit",
            "Feed latest dividend on",
            "Feed dividend payments",
            "Feed dividends checked on",
            "Feed dividend unit unknown",
        ),
        [
            (1, "Orchid Bank", "SGD", "SGD", "Dividend", "Financials", "ORCB.DEMO",
             None, None, N("1.44"), D("2026-11-03"), "No", "No", None, "Yes", "SGD",
             None, N("1.5"), D("2026-10-01"), 2, D("2026-12-31"), "No"),
            (2, "Northwind Tech", "USD", "USD", "Growth", None, "NWTK.DEMO",
             None, None, None, None, "No", "No", None, "No", None,
             D("2026-12-30"), None, None, None, None, "Yes"),
            (3, "Albion Call Option", "GBP", "USD", "Growth", None, None,
             None, None, None, None, "Yes", "No", D("2026-06-30"), "No", None,
             None, None, None, None, None, "No"),
            (4, "Harbour Private Shares", "TWD", "TWD", "Cold Storage", None, None,
             N("0.00000001"), D("2026-12-01"), None, None, "No", "Yes", None, "No",
             None, None, None, None, None, None, "No"),
        ],
    ),
    (
        "Transactions",
        "transactions.csv",
        (
            "Transaction id",
            "Date",
            "Type",
            "Instrument id",
            *INSTRUMENT,
            "Units",
            "Price per unit",
            "Fees",
            "Split new",
            "Split old",
            "Split ratio",
            "Notes",
            "Closed as",
            "Recorded at (UTC)",
        ),
        [
            (1, D("2024-01-02"), "Buy", 1, *ORCHID, N("100"), N("28.40"), N("12.34"),
             None, None, None, "first lot", None, WHEN),
            (2, D("2024-03-04"), "Split", 2, *NORTHWIND, N("0"), N("0"), N("0"),
             N("4"), N("1"), N("4"), None, None, WHEN),
            (3, D("2026-06-30"), "Sell", 3, *OPTION, N("5"), N("0"), N("0"),
             None, None, None, None, "Expired", WHEN),
        ],
    ),
    (
        "Cash",
        "cash.csv",
        (
            "Entry id",
            "Date",
            "Flow",
            "Kind",
            "Amount (S$)",
            "Related asset",
            "Conversion rate",
            "Notes",
            "Transaction id",
            "Written as",
            *INSTRUMENT,
        ),
        [
            (1, D("2023-12-29"), "Inflow", "Money Injection", N("1234567.891234"),
             None, N("1.3"), "savings", None, None, None, None, None, None),
            (2, D("2024-01-02"), "Outflow", "Purchase of Asset", N("2852.34"),
             "Orchid Bank", None, None, 1, "trade", *ORCHID),
        ],
    ),
    (
        "Other holdings",
        "other-holdings.csv",
        ("Holding id", "Name", "Type", "Currency", "Cost", "Current value",
         "As of", "Notes"),
        [
            (1, "Lake House", "Property", "SGD", N("500000"),
             "12345678901234567890.12", D("2026-12-31"), None),
        ],
    ),
    (
        "CPF and SRS",
        "cpf-and-srs.csv",
        ("Balance id", "Account", "Amount (S$)", "Notes", "As of"),
        [(1, "Ordinary", N("-5.5"), "adjusted", D("2026-12-31"))],
    ),
    (
        "History",
        "history.csv",
        (
            "Date",
            "Cost (S$)",
            "Value (S$)",
            "Cash (S$)",
            "Unrealised gain (S$)",
            "Realised gain (S$)",
            "Dividends collected (S$)",
            "Expected yearly dividends (S$)",
        ),
        [
            (D("2026-12-30"), N("100"), N("0.1"), N("-20.05"), N("10.10"), N("0"),
             N("3.5"), N("1.25")),
            (D("2026-12-31"), N("100"), N("110.10"), N("-20.05"), N("10.10"), N("0"),
             N("3.5"), N("1.25")),
        ],
    ),
    (
        "Prices",
        "prices.csv",
        ("Instrument id", *INSTRUMENT, "Date", "Price", "Source"),
        [
            (1, *ORCHID, D("2026-12-30"), N("41.123456"), "manual"),
            (1, *ORCHID, D("2026-12-31"), N("41.20"), "feed"),
            (2, *NORTHWIND, D("2026-12-31"), N("152"), "feed"),
        ],
    ),
    (
        "Exchange rates",
        "exchange-rates.csv",
        ("Pair", "Date", "Rate"),
        [
            ("GBP-SGD", D("2026-12-31"), N("1.65")),
            ("USD-SGD", D("2026-12-31"), N("1.30")),
        ],
    ),
    (
        "Markets",
        "markets.csv",
        ("Market", "Currency", "Currency symbol", "Order"),
        [
            ("SGD", "SGD", "S$", 1),
            ("USD", "USD", "US$", 2),
            ("GBP", "USD", "US$", 3),
            ("TWD", "TWD", "NT$", 4),
        ],
    ),
]  # fmt: skip


def xlsx_of(conn: sqlite3.Connection) -> dict[str, Worksheet]:
    book = load_workbook(io.BytesIO(to_xlsx(collect(conn, NOW))))
    return {sheet.title: sheet for sheet in book.worksheets}


def csv_of(conn: sqlite3.Connection) -> dict[str, list[list[str]]]:
    found = {}
    with zipfile.ZipFile(io.BytesIO(to_zip(collect(conn, NOW)))) as archive:
        for name in archive.namelist():
            data = archive.read(name)
            assert data.startswith(b"\xef\xbb\xbf"), name
            text = io.StringIO(data.decode("utf-8-sig"), newline="")
            found[name] = list(csv.reader(text))
    return found


def values(sheet: Worksheet) -> list[tuple[object, ...]]:
    return [tuple(row) for row in sheet.iter_rows(values_only=True)]


def test_every_cell_of_the_workbook(conn: sqlite3.Connection) -> None:
    fill(conn)
    sheets = xlsx_of(conn)
    assert list(sheets) == ["About", *(name for name, _, _, _ in EXPECTED)]
    for name, _, headings, rows in EXPECTED:
        expected = [headings, *(tuple(map(in_xlsx, row)) for row in rows)]
        assert values(sheets[name]) == expected, name
        for row, cells in zip(sheets[name].iter_rows(min_row=2), rows, strict=True):
            for found, cell in zip(row, cells, strict=True):
                if isinstance(cell, D):
                    assert found.number_format == "yyyy-mm-dd"
                elif isinstance(cell, N):
                    assert found.data_type == "n"


def test_every_cell_of_the_csv_files(conn: sqlite3.Connection) -> None:
    fill(conn)
    files = csv_of(conn)
    assert list(files) == ["about.csv", *(file for _, file, _, _ in EXPECTED)]
    for _, file, headings, rows in EXPECTED:
        expected = [list(headings), *(list(map(in_csv, row)) for row in rows)]
        assert files[file] == expected, file


def test_the_about_sheet(conn: sqlite3.Connection) -> None:
    fill(conn)
    about = values(xlsx_of(conn)["About"])
    assert about[0] == ("About this export", None)
    lines = {str(key): str(value) for key, value in about[1:]}
    assert lines["Exported at"] == "2027-01-02 09:30:05 +08:00"
    assert lines["Time zone"] == "Asia/Singapore"
    assert lines["Database version"] == "0012_unlisted.sql"
    assert lines["Migrations applied"].startswith("0001_initial.sql, ")
    for name, _, _, rows in EXPECTED:
        assert lines[f"Rows in {name}"] == str(len(rows))
    assert "15 significant digits" in lines["Amounts"]
    assert "apostrophe" in lines["Text in CSV files"]
    assert csv_of(conn)["about.csv"][1:] == [list(row) for row in about[1:]]


def test_an_empty_database_gives_headings_only(conn: sqlite3.Connection) -> None:
    sheets = xlsx_of(conn)
    files = csv_of(conn)
    for name, file, headings, rows in EXPECTED:
        kept = rows if name == "Markets" else []  # the app's own fixed list
        assert values(sheets[name])[0] == headings
        assert len(values(sheets[name])) == 1 + len(kept), name
        assert len(files[file]) == 1 + len(kept), name


@pytest.mark.parametrize(
    "text",
    [
        "0.1",
        "0.10",
        "1234567.891234",
        "0.00000001",
        "1E-8",
        "-13.75",
        "999999999999999",
        "99999999999.9999",
        "900000000000000000000",
        "0.000123456789012345",
        "9.99999999999999",
        "0",
    ],
)
def test_an_amount_that_fits_is_a_number_with_nothing_lost(
    conn: sqlite3.Connection, text: str
) -> None:
    put(conn, "fx_rates", pair="USD-SGD", date="2026-12-31", rate=text)
    cell = xlsx_of(conn)["Exchange rates"]["C2"]
    assert cell.data_type == "n"
    assert Decimal(repr(cell.value)) == Decimal(text)
    assert csv_of(conn)["exchange-rates.csv"][1][2] == text


@pytest.mark.parametrize(
    "text",
    [
        "1234567890123456",
        "12345678.901234567",
        "-999999999999.9999999",
        "1E+400",
        "1E-400",
        "NaN",
    ],
)
def test_an_amount_that_does_not_fit_is_text_as_stored(
    conn: sqlite3.Connection, text: str
) -> None:
    put(conn, "fx_rates", pair="USD-SGD", date="2026-12-31", rate=text)
    cell = xlsx_of(conn)["Exchange rates"]["C2"]
    assert (cell.data_type, cell.value) == ("s", text)
    assert csv_of(conn)["exchange-rates.csv"][1][2] == text


HOSTILE = [
    '=HYPERLINK("http://x","y")',
    "+1",
    "-2+3",
    "@SUM(A1)",
    "\tcmd",
    "\rcmd",
    "\ncmd",
    "＝1+1",
    "#N/A",
]


@pytest.mark.parametrize("text", HOSTILE)
def test_hostile_text_is_never_a_formula(conn: sqlite3.Connection, text: str) -> None:
    put(
        conn,
        "instruments",
        id=1,
        name=text,
        market_code="SGD",
        category="Growth",
        sector=text,
        ticker=text,
    )
    put(
        conn,
        "transactions",
        id=1,
        date="2024-01-02",
        type="Buy",
        instrument_id=1,
        units="1",
        price="1",
        remarks=text,
    )
    put(
        conn,
        "cash_entries",
        date="2024-01-02",
        flow="Inflow",
        sub_flow=text,
        amount="-1.5",
        related_asset=text,
        remarks=text,
    )
    sheets = xlsx_of(conn)
    for sheet in sheets.values():
        for row in sheet.iter_rows():
            for cell in row:
                assert cell.data_type in ("s", "n", "d"), (sheet.title, cell.value)
    # XML keeps one kind of line break: a carriage return reads back as a line feed.
    for place in ("B2", "F2", "G2"):
        assert sheets["Instruments"][place].value == text.replace("\r", "\n")
        assert sheets["Instruments"][place].data_type == "s"
    files = csv_of(conn)
    safe = text if text == "#N/A" else "'" + text
    assert files["instruments.csv"][1][1] == safe
    assert files["instruments.csv"][1][5] == safe
    assert files["instruments.csv"][1][6] == safe
    assert files["transactions.csv"][1][4:6] == [safe, safe]
    assert files["transactions.csv"][1][14] == safe
    cash = files["cash.csv"][1]
    assert [cash[3], cash[5], cash[7]] == [safe, safe, safe]
    # A negative figure in a number column stays a figure.
    assert cash[4] == "-1.5"
    assert sheets["Cash"]["E2"].value == -1.5


def test_characters_a_workbook_cannot_hold_are_replaced(
    conn: sqlite3.Connection,
) -> None:
    name = "a\x00b\x07c\x1fd\ufffee"
    put(conn, "instruments", name=name, market_code="SGD", category="Growth")
    assert xlsx_of(conn)["Instruments"]["B2"].value == "a�b�c�d�e"
    assert csv_of(conn)["instruments.csv"][1][1] == name


def test_every_table_and_column_is_accounted_for(conn: sqlite3.Connection) -> None:
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' "
        "AND name NOT LIKE 'sqlite_%'"
    )
    found = {row["name"] for row in rows}
    exported = {table.table for table in TABLES}
    assert found == exported | set(EXCLUDED_TABLES)
    assert not exported & set(EXCLUDED_TABLES)
    for table in TABLES:
        columns = {
            row["name"] for row in conn.execute(f"PRAGMA table_info({table.table})")
        }
        assert columns <= {column.key for column in table.columns}, table.table


def test_no_temporary_file_is_left(
    conn: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fill(conn)
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(scratch))
    sheets = collect(conn, NOW)
    to_xlsx(sheets)
    assert list(scratch.iterdir()) == []

    def full_disk(*_args: object) -> None:
        raise OSError("no space left")

    # Fails after a sheet's temporary file has been made.
    monkeypatch.setattr("openpyxl.worksheet._writer.WorksheetWriter.write", full_disk)
    with pytest.raises(OSError, match="no space"):
        to_xlsx(sheets)
    assert list(scratch.iterdir()) == []


def test_reading_leaves_no_transaction_open(conn: sqlite3.Connection) -> None:
    collect(conn, NOW)
    assert not conn.in_transaction
