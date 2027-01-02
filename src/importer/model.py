"""What a workbook holds, once read. Figures are Decimals, dates are dates."""

from __future__ import annotations

import datetime as dt
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

TxnType = Literal["Buy", "Sell", "Div", "Split"]
Flow = Literal["Inflow", "Outflow"]
FigureKind = Literal["instrument", "transaction"]
AdjustmentKind = Literal[
    "left_out",
    "sell_reduced",
    "running_total_typed_over",
    "as_of_replaced",
    "ticker_corrected",
]


@dataclass(frozen=True)
class Problem:
    sheet: str  # empty when it is the file as a whole
    row: int | None  # 1-based spreadsheet row
    message: str  # a sentence the owner can act on


@dataclass(frozen=True)
class Instrument:
    market_code: str
    name: str
    category: str
    sector: str | None
    ticker: str | None
    manual_price: Decimal | None
    annual_dividend_per_unit: Decimal | None


@dataclass(frozen=True)
class Transaction:
    market_code: str
    instrument_name: str  # spelt as in ``instruments``
    sheet: str
    row: int
    date: dt.date
    type: TxnType
    units: Decimal
    price: Decimal  # per unit; for Div the payout per unit
    fees: Decimal
    split_ratio: Decimal | None  # new units for each old one
    remarks: str | None


@dataclass(frozen=True)
class CashEntry:
    date: dt.date
    flow: Flow
    sub_flow: str
    amount: Decimal  # in the base currency
    related_asset: str | None
    conversion_ratio: Decimal | None
    remarks: str | None


@dataclass(frozen=True)
class HistoryRow:
    date: dt.date
    cost: Decimal
    value: Decimal
    cash: Decimal
    unrealised: Decimal
    realised: Decimal
    dividends_collected: Decimal
    expected_annual_dividends: Decimal


@dataclass(frozen=True)
class Unlisted:
    name: str
    cost: Decimal
    current_value: Decimal


@dataclass(frozen=True)
class Retirement:
    account: str  # a CPF account, or "SRS"
    amount: Decimal
    remarks: str | None


@dataclass(frozen=True)
class Rate:
    pair: str  # such as "USD-SGD"
    rate: Decimal


@dataclass(frozen=True)
class SheetFigure:
    """What the spreadsheet itself worked out, to compare with the app's.

    For an instrument: its Stock Summary row. For a transaction: the running
    figures of its row, with ``realised`` the gain of that sale. None is "not
    available".
    """

    kind: FigureKind
    market_code: str
    name: str
    sheet: str
    row: int
    transaction_index: int | None  # into ``transactions``
    units: Decimal | None
    cost: Decimal | None
    realised: Decimal | None
    dividends: Decimal | None


@dataclass(frozen=True)
class Formula:
    sheet: str
    cell: str
    formula: str


@dataclass(frozen=True)
class Adjustment:
    """Something the import changes or leaves out. Not a problem."""

    sheet: str
    row: int  # 1-based spreadsheet row
    name: str  # of the instrument
    kind: AdjustmentKind
    message: str


@dataclass(frozen=True)
class ParsedWorkbook:
    instruments: tuple[Instrument, ...]
    transactions: tuple[Transaction, ...]  # in sheet order
    cash_entries: tuple[CashEntry, ...]
    history: tuple[HistoryRow, ...]  # one for each date, oldest first
    unlisted: tuple[Unlisted, ...]
    retirement: tuple[Retirement, ...]
    rates: tuple[Rate, ...]
    as_of: dt.date  # of the manual prices and balances
    sheet_figures: tuple[SheetFigure, ...]
    formulas: tuple[Formula, ...]
    skipped_rows: Mapping[str, int]  # padding rows, by sheet
    history_duplicates: int  # rows replaced by a later one of the same date
    adjustments: tuple[Adjustment, ...] = ()
    # Whether crypto was left out; None if the workbook has no crypto rows.
    crypto_left_out: bool | None = None

    @property
    def counts(self) -> dict[str, int]:
        """How many of each kind would be imported."""
        return {
            "instruments": len(self.instruments),
            "transactions": len(self.transactions),
            "cash_entries": len(self.cash_entries),
            "history": len(self.history),
            "unlisted": len(self.unlisted),
            "retirement": len(self.retirement),
            "rates": len(self.rates),
        }
