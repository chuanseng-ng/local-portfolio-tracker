"""Builds .xlsx bytes in the layout the importer reads. Every name and figure
here is invented.

``happy()`` gives the sheets as lists of rows, which a test changes before
``build()`` writes them with openpyxl.
"""

from __future__ import annotations

import datetime as dt
import io
import re
import zipfile
from typing import Any

from openpyxl import Workbook
from openpyxl.utils.cell import coordinate_from_string

Rows = list[list[Any]]
Sheets = dict[str, Rows]

TRANSACTION_HEADER = [
    "Date",
    "Type",
    "Stock",
    "Transacted Units",
    "Transacted Price (per unit)",
    "Fees",
    "Stock Split Ratio",
    "Cumulative Units",
    "Cumulative Cost",
    "Gains/Losses from Sale",
    "Remarks",
    "Helper Column",  # ignored
]
# Column A's header cell varies between tabs, and is not read.
STOCK_HEADER = [
    "Total: 2",
    "Stock Name",
    "Yahoo Quote",
    "Manual Price",
    "Last DPU",
    "Units",
    "Cost",
    "Realised Gain/Loss",
    "Dividends Collected",
    "Category",
]
CASH_HEADER = [
    "Date",
    "Money Flow",
    "Sub Money Flow",
    "Amount (Base Currency)",
    "Corresponding Asset",
    "Currency Conversion Ratio",
    "Remarks",
]
HISTORY_HEADER = [
    "Date Time",
    "Portfolio Cost",
    "Portfolio Value",
    "Cash",
    "Unrealized Gains / Losses",
    "Realized Gains / Losses",
    "Dividends Collected",
    "Expected Annual Dividends",
]

# Where the formulas of the happy workbook are, and what they last came to.
RATE_FORMULA = '=GOOGLEFINANCE("CURRENCY:USDSGD")'
CACHED = {("Ref", "B1"): 1.35}


def day(year: int, month: int, date: int) -> dt.datetime:
    return dt.datetime(year, month, date)


def padding() -> list[Any]:
    """A template row: nothing typed, but formulas that have left something."""
    return [None, None, None, 0, 0, 0, None, 0, "Error", 0, None, "Error"]


def txn(
    date: Any,
    kind: Any,
    stock: Any,
    units: Any = None,
    price: Any = None,
    fees: Any = None,
    ratio: Any = None,
    total_units: Any = None,
    total_cost: Any = None,
    gain: Any = None,
    remarks: Any = None,
) -> list[Any]:
    return [
        date,
        kind,
        stock,
        units,
        price,
        fees,
        ratio,
        total_units,
        total_cost,
        gain,
        remarks,
        None,
    ]


def _transactions(*rows: list[Any]) -> Rows:
    return [list(TRANSACTION_HEADER), *rows, padding(), padding()]


def _summary(*rows: list[Any]) -> Rows:
    return [list(STOCK_HEADER), *rows, ["Archive", None, None, None, None, 0, 0, 0, 0]]


def _portfolio_summary() -> Rows:
    rows: Rows = [[None] * 7 for _ in range(24)]

    def put(cell: str, value: Any) -> None:
        column, row = coordinate_from_string(cell)
        rows[row - 1][ord(column) - ord("A")] = value

    put("A1", "Manual Update Date:")
    put("B1", day(2024, 6, 30))
    put("B3", "Cost")
    put("C3", "Current Value")
    put("A4", "Cash Register")
    put("B4", "=SUM('Cash Register'!D2:D9)")
    put("C4", "=B4")
    put("A5", "USD Securities in Base Currency")
    put("B5", "='Stock Summary USD'!G2*Ref!B1")
    put("C5", 1234)  # a typed figure: no formula to collect
    put("E8", "Unlisted\nSecurities")
    put("F8", "Cost")
    put("G8", "Current\nAmount")
    for number, row in enumerate(
        [
            ("Maple Savings Plan", 5000, 5600),
            ("Cedar Bond Note", "$2,000.00", "2,050"),
            ("Empty Slot", 0, None),
            ("Others", 0, 0),
        ],
        9,
    ):
        put(f"E{number}", row[0])
        put(f"F{number}", row[1])
        put(f"G{number}", row[2])
    put("E14", "SRS")
    put("F14", 15300.5)
    put("E16", "CPF")
    put("F16", "Amount")
    put("G16", "Remarks")
    put("E17", "Ordinary Account")
    put("F17", 40000)
    put("G17", "-")
    put("E18", "Special Account")
    put("F18", 12000.25)
    put("G18", "Top-up in June")
    put("E19", "Bonus Splitting")
    put("E20", "Holiday fund")
    put("F20", 999)
    return rows


def happy() -> Sheets:
    """A small complete workbook whose own figures agree with the ledger's."""
    return {
        "Transactions": _transactions(
            txn(
                day(2024, 1, 2), "Buy", "Orchid Bank", 100, 10, 5, None, 100, 1005
            ),  # row 2
            txn(
                day(2024, 2, 1),
                "Buy",
                "Harbourfront REIT",
                1000,
                0.5,
                2,
                None,
                1000,
                502,
            ),
            txn(
                day(2024, 3, 1),
                "Div",
                "orchid  bank",
                100,
                0.2,
                None,
                None,
                100,
                1005,
                20,  # the sheet puts a dividend's amount in the gain column
                remarks="Half-year payout",
            ),
            txn(day(2024, 3, 4), "Buy", "Old Pier Trust", 10, 1, None, None, 10, 10),
            txn(day(2024, 4, 4), "Sell", "Old Pier Trust", 10, 2, None, None, 0, 0, 10),
            txn(
                day(2024, 6, 3), "Sell", "Orchid Bank", 40, 12, 3, None, 60, 603, 75
            ),  # row 7
        ),
        "Transactions USD": _transactions(
            txn(day(2024, 1, 10), "Buy", "Northwind Tech", 10, 200, 1, None, 10, 2001),
            txn(
                day(2024, 5, 1),
                "Split",
                "Northwind Tech",
                ratio=2,
                total_units=20,
                total_cost=2001,
            ),
        ),
        "Transactions GBP": _transactions(
            txn(day(2024, 4, 2), "Buy", "Meridian World Fund", 5, 80, 0, None, 5, 400),
        ),
        "Transactions TWD": _transactions(
            txn(
                day(2024, 4, 3), "Buy", "Lotus Foundry", 1000, 30, 20, None, 1000, 30020
            ),
        ),
        "Stock Summary": _summary(
            [
                "Dividend",
                "Orchid Bank",
                " orc.si ",
                "--",
                0.4,
                60,
                603,
                75,
                20,
                "Banks",
            ],
            [
                "Dividend",
                "Harbourfront REIT",
                "HBF.SI",
                None,
                0.03,
                1000,
                502,
                0,
                0,
                "REITs",
            ],
        ),
        "Stock Summary USD": _summary(
            ["Growth", "Northwind Tech", "NWT", "$150.25", None, 20, 2001, 0, 0, None],
        ),
        "Stock Summary GBP": _summary(
            [
                "Cold Storage",
                "Meridian World Fund",
                "--",
                90,
                "--",
                5,
                400,
                0,
                0,
                "World",
            ],
        ),
        "Stock Summary TWD": _summary(
            ["Growth", "Lotus Foundry", "", "", 1.5, 1000, 30020, 0, 0, ""],
        ),
        "Cash Register": [
            list(CASH_HEADER),
            [day(2024, 1, 1), "Inflow", "Savings", 20000, None, None, "Opening"],
            [
                day(2024, 1, 10),
                "Outflow",
                "Purchase",
                2701.35,
                "Northwind Tech",
                1.35,
                None,
            ],
            [None, None, None, 0, None, None, None],
        ],
        "Portfolio History": [
            list(HISTORY_HEADER),
            [day(2024, 5, 31), 4000, 4200, 500, 200, 75, 20, 90],
            [day(2024, 6, 30), 4100.55, 4350, 450.5, 249.45, 85, 20, 95],
            [None, 0, 0, 0, 0, 0, 0, 0],
        ],
        "Portfolio Summary": _portfolio_summary(),
        "Ref": [
            ["Rates", RATE_FORMULA, 0.042],
            [None, "USD-SGD", "TWD-SGD"],
        ],
        "Yrly": [
            ["Year", "Dividends", "Realised"],
            [2024, "=SUM(Transactions!J2:J99)", "='Stock Summary'!H2"],
        ],
    }


def build(
    sheets: Sheets | None = None, cached: dict[tuple[str, str], Any] | None = None
) -> bytes:
    """Write the sheets to .xlsx bytes.

    ``cached`` is what a formula cell last came to, which a spreadsheet program
    saves beside the formula and openpyxl does not.
    """
    sheets = happy() if sheets is None else sheets
    cached = CACHED if cached is None else cached
    book = Workbook()
    book.remove(book.worksheets[0])
    for title, rows in sheets.items():
        sheet = book.create_sheet(title)
        for row_number, row in enumerate(rows, 1):
            for column, value in enumerate(row, 1):
                if value is not None:
                    sheet.cell(row_number, column, value)
    out = io.BytesIO()
    book.save(out)
    return _with_cached(out.getvalue(), book.sheetnames, cached)


def _with_cached(
    data: bytes, titles: list[str], cached: dict[tuple[str, str], Any]
) -> bytes:
    wanted = {key: value for key, value in cached.items() if key[0] in titles}
    if not wanted:
        return data
    parts: dict[str, list[tuple[str, Any]]] = {}
    for (sheet, cell), value in wanted.items():
        name = f"xl/worksheets/sheet{titles.index(sheet) + 1}.xml"
        parts.setdefault(name, []).append((cell, value))

    def rewrite(name: str, content: bytes) -> bytes:
        text = content.decode()
        for cell, value in parts[name]:
            text = re.sub(
                rf'(<c r="{cell}"[^>]*><f>[^<]*</f>)(?:<v\s*/>|<v></v>)',
                rf"\g<1><v>{value}</v>",
                text,
            )
        return text.encode()

    return rezip(data, {name: rewrite for name in parts})


def rezip(data: bytes, changes: dict[str, Any]) -> bytes:
    """The same archive, with the named members passed through a function."""
    out = io.BytesIO()
    with (
        zipfile.ZipFile(io.BytesIO(data)) as source,
        zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as target,
    ):
        for name in source.namelist():
            content = source.read(name)
            if name in changes:
                content = changes[name](name, content)
            target.writestr(name, content)
    return out.getvalue()


def with_member(data: bytes, name: str, content: bytes) -> bytes:
    """The same archive with one more member."""
    out = io.BytesIO(data)
    with zipfile.ZipFile(out, "a", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(name, content)
    return out.getvalue()
