"""Workbook bytes to a ``ParsedWorkbook``, or a list of what is wrong.

Nothing here touches the database. Every problem that can be found is, so that
the owner can put the spreadsheet right in one go.
"""

from __future__ import annotations

import datetime as dt
import re
import time
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field, replace
from decimal import ROUND_HALF_UP, Decimal, localcontext
from typing import get_args

from domain.ledger import LedgerError, Txn, apply, compute_position
from importer import formulas
from importer.archive import (
    MAX_COLUMNS,
    Budget,
    Clock,
    FileRefused,
    Grid,
    read_values,
)
from importer.cells import (
    UNCACHED,
    UNSAVED,
    CellError,
    is_blank,
    is_error,
    normalise_label,
    parse_date,
    parse_number,
    shown,
)
from importer.model import (
    Adjustment,
    CashEntry,
    Flow,
    HistoryRow,
    Instrument,
    ParsedWorkbook,
    Problem,
    Rate,
    Retirement,
    SheetFigure,
    Transaction,
    TxnType,
    Unlisted,
)
from setup.money import fmt_units

# Each tab of trades, its tab of instruments, and their market.
_MARKET_SHEETS = (
    ("Transactions", "Stock Summary", "SGD"),
    ("Transactions USD", "Stock Summary USD", "USD"),
    ("Transactions GBP", "Stock Summary GBP", "GBP"),
    ("Transactions TWD", "Stock Summary TWD", "TWD"),
)
_CASH = "Cash Register"
_HISTORY = "Portfolio History"
# The symbol text amounts may carry: each market's, and the base currency's.
_BASE = "S$"
_SYMBOLS = {"SGD": _BASE, "USD": "US$", "GBP": "US$", "TWD": "NT$"}
_REQUIRED = (
    *(name for trades, summary, _ in _MARKET_SHEETS for name in (trades, summary)),
    _CASH,
    _HISTORY,
    formulas.SUMMARY,
    formulas.REF,
)

_TRANSACTION_HEADERS = (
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
)
_STOCK_HEADERS = (
    "Stock Name",
    "Yahoo Quote",
    "Manual Price",
    "Last DPU",
    "Units",
    "Cost",
    "Realised Gain/Loss",
    "Dividends Collected",
)
_SECTOR = "Category"  # optional; column A is the category proper
_CASH_HEADERS = (
    "Date",
    "Money Flow",
    "Sub Money Flow",
    "Amount (Base Currency)",
    "Corresponding Asset",
    "Currency Conversion Ratio",
    "Remarks",
)
_HISTORY_HEADERS = (
    "Date Time",
    "Portfolio Cost",
    "Portfolio Value",
    "Cash",
    "Unrealized Gains / Losses",
    "Realized Gains / Losses",
    "Dividends Collected",
    "Expected Annual Dividends",
)

CATEGORIES = ("Dividend", "Growth", "Cold Storage", "Archive", "Cash")
_ARCHIVE = "Archive"
_CRYPTO = "crypto"  # the sector the owner may leave out
_MIXED = "{} is Crypto on one row and not on another."
# As long as the app's own forms allow.
_MAX_NAME, _MAX_SECTOR, _MAX_TICKER = 200, 40, 20
_UNITS_DP = 8  # the finest the app holds
_MONEY_DP = 10  # far below a cent: only a float's noise is lost
_UNITS_TOLERANCE = Decimal("0.000001")  # units no further apart are the same
_PAIR = re.compile(r"[A-Z]{3}-SGD")
# A ticker with a colon where the price feed has a dot: ABCD:L.
_COLON_TICKER = re.compile(r"([A-Z0-9]+):([A-Z]+)")
# The exchange suffixes the price feed writes after a dot. Only before one of
# these is a colon a dot: anything else may be an exchange or a pair, and stays.
# Migration 0013 carries a copy of this list and of the next.
_SUFFIXES = frozenset(
    "AS AX BK BO BR CO DE F HE HK IR JK KL KQ KS L LS MC MI MX NS NZ OL PA SA SI "  # noqa: SIM905
    "SS ST SW SZ T TO TW TWO V VI".split()
)
# Exchanges written before the colon: what follows them is not a suffix.
_EXCHANGES = frozenset(
    "AMEX AMS ARCA ASX BATS BIT BKK BME BOM CPH CRYPTO CURRENCY CVE EBR ELI EPA "  # noqa: SIM905
    "ETR FOREX FRA HEL HKG IDX INDEXDJX INDEXNASDAQ INDEXSP ISE JSE KLSE KRX LON "
    "LSE MUTF NASDAQ NSE NYSE NYSEARCA NZE OTC OTCMKTS SGX SHA SHE STO SWX TPE "
    "TSE TSX TSXV VIE".split()
)
MAX_PROBLEMS = 200


def _fit(number: Decimal, places: int) -> Decimal:
    """``number`` to at most so many places."""
    exponent = number.as_tuple().exponent
    if not isinstance(exponent, int) or exponent >= -places:
        return number
    with localcontext(prec=60):
        rounded = number.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)
        return Decimal(f"{rounded.normalize():f}")


def _key(name: str) -> str:
    """The same for names that differ only by case or spacing."""
    return normalise_label(name).casefold()


def _dotted(ticker: str | None) -> str | None:
    """``ABCD:L`` as ``ABCD.L``; any other ticker as it is."""
    found = _COLON_TICKER.fullmatch(ticker or "")
    if found is None or found[1] in _EXCHANGES or found[2] not in _SUFFIXES:
        return ticker
    return f"{found[1]}.{found[2]}"


def _at(grid: Grid, row: int, column: int) -> object:
    """The value at a row and column counted from 0; None outside the sheet."""
    if 0 <= row < len(grid) and 0 <= column < len(grid[row]):
        return grid[row][column]
    return None


def _label(grid: Grid, row: int, column: int) -> str:
    return normalise_label(_at(grid, row, column)).casefold()


def _find(grid: Grid, label: str) -> list[tuple[int, int]]:
    return [
        (row, column)
        for row in range(len(grid))
        for column in range(min(len(grid[row]), MAX_COLUMNS))
        if _label(grid, row, column) == label
    ]


@dataclass
class _Problems:
    found: list[Problem] = field(default_factory=list)

    def add(self, sheet: str, row: int | None, message: str) -> None:
        self.found.append(Problem(sheet, row, message))

    def listed(self) -> list[Problem]:
        more = len(self.found) - MAX_PROBLEMS
        if more <= 0:
            return self.found
        noun = "problem" if more == 1 else "problems"
        return [
            *self.found[:MAX_PROBLEMS],
            Problem("", None, f"And {more} more {noun}."),
        ]


@dataclass
class _Row:
    """One data row, read cell by cell; a bad cell is noted and spoils it."""

    problems: _Problems
    sheet: str
    number: int
    values: dict[str, object]
    symbol: str = _BASE
    ok: bool = True

    def fail(self, message: str) -> None:
        self.problems.add(self.sheet, self.number, message)
        self.ok = False

    def text(self, header: str, *, required: bool = False) -> str | None:
        value = self.values.get(header)
        if value is UNCACHED:
            self.fail(f"{header} {UNSAVED}.")
            return None
        if is_blank(value):
            if required:
                self.fail(f"{header} is blank.")
            return None
        if is_error(value):
            self.fail(f"{header} holds the error {shown(value)}.")
            return None
        return str(value).strip()

    def number_of(
        self,
        header: str,
        *,
        places: int | None = _MONEY_DP,
        required: bool = False,
        minimum: int | None = None,
        positive: bool = False,
    ) -> Decimal | None:
        try:
            number = parse_number(self.values.get(header), self.symbol, percent=False)
        except CellError as error:
            self.fail(f"{header} {error}.")
            return None
        if number is None:
            if required:
                self.fail(f"{header} is blank.")
            return None
        if places is not None:
            number = _fit(number, places)
        if positive and number <= 0:
            self.fail(f"{header} must be more than 0.")
        elif minimum is not None and number < minimum:
            self.fail(f"{header} cannot be negative.")
        return number

    def date_of(self, header: str, today: dt.date) -> dt.date:
        try:
            day = parse_date(self.values.get(header))
        except CellError as error:
            self.fail(f"{header} {error}.")
            return today
        if day is None:
            self.fail(f"{header} is blank.")
            return today
        if day > today:
            self.fail(f"{header} is in the future.")
        return day

    def figure(self, header: str) -> Decimal | None:
        """A figure that is only compared with: unreadable is not available."""
        try:
            number = parse_number(self.values.get(header), self.symbol, percent=False)
        except CellError:
            return None
        return None if number is None else _fit(number, _MONEY_DP)


def _rows(
    problems: _Problems,
    budget: Budget,
    sheet: str,
    grid: Grid,
    required: Sequence[str],
    optional: Sequence[str] = (),
    first_column: int = 0,
    symbol: str = _BASE,
) -> Iterator[_Row]:
    """The rows under the header row, with their cells named by header.

    None at all if a required header is missing.
    """
    headers: dict[str, int] = {}
    for column in range(first_column, len(grid[0]) if grid else 0):
        headers.setdefault(_label(grid, 0, column), column)
    missing = [name for name in required if name.casefold() not in headers]
    for name in missing:
        problems.add(sheet, 1, f"The column {name} is missing from row 1.")
    if missing:
        return
    columns = {
        name: headers[name.casefold()]
        for name in (*required, *optional)
        if name.casefold() in headers
    }
    for index in range(1, len(grid)):
        budget.check()
        values = {name: _at(grid, index, column) for name, column in columns.items()}
        values[""] = _at(grid, index, 0)
        yield _Row(problems, sheet, index + 1, values, symbol)


def _padding(row: _Row, grid: Grid, skipped: dict[str, int]) -> None:
    """Count a template row that holds something; an empty one is nothing."""
    if not all(is_blank(value) for value in grid[row.number - 1]):
        skipped[row.sheet] = skipped.get(row.sheet, 0) + 1


@dataclass
class _LeftOut:
    """A crypto instrument, and how many of its rows went with it."""

    sheet: str
    row: int
    name: str
    trades: int = 0
    cash: int = 0

    def adjustment(self) -> Adjustment:
        trades = "transaction row" if self.trades == 1 else "transaction rows"
        cash = "cash row" if self.cash == 1 else "cash rows"
        return Adjustment(
            self.sheet,
            self.row,
            self.name,
            "left_out",
            f"{self.name} is crypto, so it is left out, with {self.trades} "
            f"{trades} and {self.cash} {cash}.",
        )


@dataclass
class _Reading:
    today: dt.date
    budget: Budget
    leave_out_crypto: bool = True
    has_crypto: bool = False
    problems: _Problems = field(default_factory=_Problems)
    instruments: dict[tuple[str, str], Instrument] = field(default_factory=dict)
    left_out: dict[tuple[str, str], _LeftOut] = field(default_factory=dict)
    changed: list[Adjustment] = field(default_factory=list)  # of trade rows
    transactions: list[Transaction] = field(default_factory=list)
    figures: list[SheetFigure] = field(default_factory=list)
    skipped: dict[str, int] = field(default_factory=dict)
    # The first sheet to name each instrument that is imported, in any market.
    named_on: dict[str, str] = field(default_factory=dict)

    def crypto_names_used_elsewhere(self) -> None:
        """The cash register has no market: a name there must mean one thing."""
        for (_, key), gone in self.left_out.items():
            if other := self.named_on.get(key):
                self.problems.add(
                    gone.sheet,
                    gone.row,
                    f"{shown(gone.name)} is crypto on {gone.sheet} and not on "
                    f"{other}; rename one so its cash rows can be told apart.",
                )

    def summary(self, sheet: str, market: str, grid: Grid) -> None:
        rows = _rows(
            self.problems,
            self.budget,
            sheet,
            grid,
            _STOCK_HEADERS,
            (_SECTOR,),
            first_column=1,
            symbol=_SYMBOLS[market],
        )
        for row in rows:
            if is_blank(row.values["Stock Name"]):
                _padding(row, grid, self.skipped)
                continue
            if row.values["Stock Name"] is UNCACHED:
                row.fail(f"Stock Name {UNSAVED}.")
                continue
            crypto = normalise_label(row.values.get(_SECTOR)).casefold() == _CRYPTO
            self.has_crypto |= crypto
            if crypto and self.leave_out_crypto:
                self._leave_out(row, market)
            else:
                self._instrument(row, market)

    def _leave_out(self, row: _Row, market: str) -> None:
        """A crypto row: nothing else of it is read."""
        name = normalise_label(row.values["Stock Name"])[:_MAX_NAME]
        key = market, _key(name)
        if key in self.instruments:
            row.fail(_MIXED.format(shown(name)))
            return
        self.left_out.setdefault(key, _LeftOut(row.sheet, row.number, name))

    def _instrument(self, row: _Row, market: str) -> None:
        name = normalise_label(row.text("Stock Name"))
        if len(name) > _MAX_NAME:
            row.fail(f"Stock Name is longer than {_MAX_NAME} characters.")
        typed = normalise_label(row.values[""])
        category = next(
            (c for c in CATEGORIES if c.casefold() == typed.casefold()), None
        )
        if row.values[""] is UNCACHED:
            row.fail(f"The Category in column A {UNSAVED}.")
        elif category is None:
            held = f'"{shown(typed)}"' if typed else "blank"
            row.fail(
                f"The Category in column A is {held}. Use one of "
                f"{', '.join(CATEGORIES)}."
            )
        sector = row.text(_SECTOR)
        if sector and len(sector) > _MAX_SECTOR:
            row.fail(f"The {_SECTOR} is longer than {_MAX_SECTOR} characters.")
        typed_ticker = self._ticker(row)
        ticker = _dotted(typed_ticker)
        # A price of nothing is how the template says "no manual price".
        manual = row.number_of("Manual Price", minimum=0) or None
        dpu = row.number_of("Last DPU", minimum=0)
        figure = SheetFigure(
            kind="instrument",
            market_code=market,
            name=name,
            sheet=row.sheet,
            row=row.number,
            transaction_index=None,
            units=row.figure("Units"),
            cost=row.figure("Cost"),
            realised=row.figure("Realised Gain/Loss"),
            dividends=row.figure("Dividends Collected"),
        )
        if name and (market, _key(name)) in self.instruments:
            row.fail(f"{shown(name)} is already on a row above.")
        if name and (market, _key(name)) in self.left_out:
            row.fail(_MIXED.format(shown(name)))
        if not row.ok or category is None:
            return
        self.instruments[market, _key(name)] = Instrument(
            market, name, category, sector, ticker, manual, dpu
        )
        self.named_on.setdefault(_key(name), row.sheet)
        self.figures.append(figure)
        if ticker != typed_ticker:
            self.changed.append(
                Adjustment(
                    row.sheet,
                    row.number,
                    name,
                    "ticker_corrected",
                    f"{name}: the ticker {typed_ticker} is imported as {ticker}, "
                    "the form the price feed uses.",
                )
            )

    def _ticker(self, row: _Row) -> str | None:
        value = row.values["Yahoo Quote"]
        if isinstance(value, str) and value.strip() in ("-", "--"):
            return None
        text = row.text("Yahoo Quote")
        if text is None:
            return None
        ticker = text.upper()
        if len(ticker) > _MAX_TICKER:
            row.fail(f"The ticker is longer than {_MAX_TICKER} characters.")
        elif not any(c.isalnum() for c in ticker):
            row.fail("The ticker needs at least one letter or number.")
        return ticker

    def trades(self, sheet: str, market: str, grid: Grid) -> None:
        for row in _rows(
            self.problems,
            self.budget,
            sheet,
            grid,
            _TRANSACTION_HEADERS,
            symbol=_SYMBOLS[market],
        ):
            if all(is_blank(row.values[h]) for h in ("Date", "Type", "Stock")):
                _padding(row, grid, self.skipped)
                continue
            stock = _key(normalise_label(row.values["Stock"])[:_MAX_NAME])
            if gone := self.left_out.get((market, stock)):
                gone.trades += 1
                continue
            self._transaction(row, market)

    def _transaction(self, row: _Row, market: str) -> None:
        day = row.date_of("Date", self.today)
        typed = row.text("Type", required=True)
        kind: TxnType | None = next(
            (k for k in get_args(TxnType) if k.casefold() == (typed or "").casefold()),
            None,
        )
        if typed and kind is None:
            row.fail(f'Type is "{shown(typed)}". Use Buy, Sell, Div or Split.')
        name = normalise_label(row.text("Stock", required=True))
        if len(name) > _MAX_NAME:
            row.fail(f"Stock is longer than {_MAX_NAME} characters.")
        split = kind == "Split"
        units = row.number_of(
            "Transacted Units",
            places=_UNITS_DP,
            required=not split,
            positive=not split,
            minimum=0,
        )
        price = row.number_of(
            "Transacted Price (per unit)", required=not split, minimum=0
        )
        fees = row.number_of("Fees", minimum=0)
        ratio = None
        if split:
            # As the cell holds it: rounding first would leave part of a unit.
            ratio = row.number_of(
                "Stock Split Ratio", places=None, required=True, positive=True
            )
        remarks = row.text("Remarks")
        if not row.ok or kind is None:
            return
        known = self.instruments.get((market, _key(name)))
        if known is None:
            # Fully sold and taken off the summary since.
            known = Instrument(market, name, _ARCHIVE, None, None, None, None)
            self.instruments[market, _key(name)] = known
            self.named_on.setdefault(_key(name), row.sheet)
        self.figures.append(
            SheetFigure(
                kind="transaction",
                market_code=market,
                name=known.name,
                sheet=row.sheet,
                row=row.number,
                transaction_index=len(self.transactions),
                units=row.figure("Cumulative Units"),
                cost=row.figure("Cumulative Cost"),
                realised=row.figure("Gains/Losses from Sale"),
                dividends=None,
            )
        )
        self.transactions.append(
            Transaction(
                market_code=market,
                instrument_name=known.name,
                sheet=row.sheet,
                row=row.number,
                date=day,
                type=kind,
                units=units or Decimal(0),
                price=price or Decimal(0),
                fees=fees or Decimal(0),
                split_ratio=ratio,
                remarks=remarks,
            )
        )

    def typed_over_totals(self, first: int) -> None:
        """Rows whose ``Cumulative Units`` does not follow from the one above.

        Asked of the sheet's own figures, in sheet order, before any sell is
        reduced: the formula above the row worked from the units as typed.
        """
        running: dict[str, Decimal] = {}
        for figure in self.figures:
            index = figure.transaction_index
            if index is None or index < first:
                continue
            item = self.transactions[index]
            key = _key(item.instrument_name)
            before = running.get(key, Decimal(0))
            with localcontext(prec=60):
                if item.type == "Buy":
                    computed = before + item.units
                elif item.type == "Sell":
                    computed = before - item.units
                elif item.type == "Split" and item.split_ratio is not None:
                    computed = before * item.split_ratio
                else:
                    computed = before
            typed = figure.units
            running[key] = computed if typed is None else typed
            if typed is not None and abs(typed - computed) > _UNITS_TOLERANCE:
                self.changed.append(
                    Adjustment(
                        item.sheet,
                        item.row,
                        item.instrument_name,
                        "running_total_typed_over",
                        f"{item.instrument_name}: the running total on this row "
                        f"was typed in as {fmt_units(typed)} where the rows give "
                        f"{fmt_units(computed)}, so the rows are used.",
                    )
                )

    def reduce_oversells(self, first: int) -> None:
        """A sell of more than is held sells what is held.

        For the transactions from ``first`` on, which are one market's, each
        instrument taken in the ledger's order. A sell with nothing held is
        left alone: that is no sale, and the ledger check reports it.
        """
        histories: dict[str, list[int]] = {}
        for index in range(first, len(self.transactions)):
            name = _key(self.transactions[index].instrument_name)
            histories.setdefault(name, []).append(index)
        for indexes in histories.values():
            indexes.sort(key=lambda i: (self.transactions[i].date, i))
            position = compute_position([])
            for index in indexes:
                item = self.transactions[index]
                selling = item.type == "Sell" and position.units > 0
                if selling and abs(item.units - position.units) <= _UNITS_TOLERANCE:
                    # All of it, give or take a split's rounding: no adjustment.
                    item = replace(item, units=position.units)
                    self.transactions[index] = item
                elif selling and position.units < item.units:
                    day = f"{item.date.day} {item.date:%b %Y}"
                    held = fmt_units(position.units)
                    self.changed.append(
                        Adjustment(
                            item.sheet,
                            item.row,
                            item.instrument_name,
                            "sell_reduced",
                            f"{item.instrument_name}: the sheet sells "
                            f"{fmt_units(item.units)} units on {day} when {held} "
                            f"are held, so {held} are imported.",
                        )
                    )
                    item = replace(item, units=position.units)
                    self.transactions[index] = item
                try:
                    position = apply(position, ledger_txn(item))
                except LedgerError:
                    break  # the ledger check says what is wrong

    def adjustments(self) -> tuple[Adjustment, ...]:
        return (*(item.adjustment() for item in self.left_out.values()), *self.changed)

    def cash(self, grid: Grid) -> list[CashEntry]:
        entries = []
        gone = {name: item for (_, name), item in reversed(self.left_out.items())}
        for row in _rows(self.problems, self.budget, _CASH, grid, _CASH_HEADERS):
            if all(is_blank(row.values[h]) for h in ("Date", "Money Flow")):
                _padding(row, grid, self.skipped)
                continue
            asset_name = normalise_label(row.values["Corresponding Asset"])[:_MAX_NAME]
            if asset_name and (left := gone.get(_key(asset_name))):
                left.cash += 1
                continue
            day = row.date_of("Date", self.today)
            typed = row.text("Money Flow", required=True)
            flow: Flow | None = next(
                (f for f in get_args(Flow) if f.casefold() == (typed or "").casefold()),
                None,
            )
            if typed and flow is None:
                row.fail(f'Money Flow is "{shown(typed)}". Use Inflow or Outflow.')
            sub_flow = row.text("Sub Money Flow") or ""
            amount = row.number_of("Amount (Base Currency)", required=True)
            if amount is not None and amount < 0:
                row.fail(
                    "Amount (Base Currency) is negative; use Outflow for money "
                    "going out."
                )
            asset = row.text("Corresponding Asset")
            ratio = row.number_of("Currency Conversion Ratio")
            remarks = row.text("Remarks")
            if row.ok and flow is not None and amount is not None:
                entries.append(
                    CashEntry(day, flow, sub_flow, amount, asset, ratio, remarks)
                )
        return entries

    def history(self, grid: Grid) -> tuple[list[HistoryRow], int]:
        by_date: dict[dt.date, HistoryRow] = {}
        duplicates = 0
        for row in _rows(self.problems, self.budget, _HISTORY, grid, _HISTORY_HEADERS):
            if is_blank(row.values["Date Time"]):
                _padding(row, grid, self.skipped)
                continue
            day = row.date_of("Date Time", self.today)
            amounts = [
                row.number_of(header, required=True) for header in _HISTORY_HEADERS[1:]
            ]
            if row.ok:
                duplicates += day in by_date
                by_date[day] = HistoryRow(day, *(a or Decimal(0) for a in amounts))
        return [by_date[day] for day in sorted(by_date)], duplicates

    def labelled_number(
        self, grid: Grid, row: int, column: int, what: str
    ) -> Decimal | None:
        """A figure of the summary tab; None if blank or, noted, unreadable."""
        try:
            number = parse_number(_at(grid, row, column), _BASE, percent=False)
        except CellError as error:
            self.problems.add(formulas.SUMMARY, row + 1, f"The {what} {error}.")
            return None
        return None if number is None else _fit(number, _MONEY_DP)

    def labelled_text(self, grid: Grid, row: int, column: int, what: str) -> str:
        """A name or remark of the summary tab, as one line."""
        value = _at(grid, row, column)
        if value is UNCACHED:
            self.problems.add(formulas.SUMMARY, row + 1, f"The {what} {UNSAVED}.")
            return ""
        return normalise_label(value)

    def as_of(self, grid: Grid) -> dt.date:
        for row, column in _find(grid, "manual update date:"):
            cell = _at(grid, row, column + 1)
            try:
                day = parse_date(cell) or self.today
            except CellError as error:
                if cell is UNCACHED:
                    self.problems.add(
                        formulas.SUMMARY,
                        row + 1,
                        f"The Manual Update Date {error}.",
                    )
                break
            if day <= self.today:
                return day
            typed, used = (f"{d.day} {d:%b %Y}" for d in (day, self.today))
            self.changed.append(
                Adjustment(
                    formulas.SUMMARY,
                    row + 1,
                    "",
                    "as_of_replaced",
                    f"The Manual Update Date, {typed}, is in the future, so manual "
                    f"prices and balances are dated {used}, the day of the import.",
                )
            )
            break
        return self.today

    def balances(self, grid: Grid) -> tuple[list[Unlisted], list[Retirement]]:
        unlisted: list[Unlisted] = []
        retirement: list[Retirement] = []
        start = next(
            (
                (row, column)
                for row, column in _find(grid, "unlisted securities")
                if _label(grid, row, column + 2) == "current amount"
            ),
            None,
        )
        if start is None:
            self.problems.add(
                formulas.SUMMARY,
                None,
                "The Unlisted Securities table, headed Current Amount, was not found.",
            )
            return unlisted, retirement
        header, column = start

        for row in range(header + 1, len(grid)):
            if _at(grid, row, column) is UNCACHED:
                self.labelled_text(grid, row, column, "name in the unlisted table")
                continue
            name = normalise_label(_at(grid, row, column))
            key = name.casefold()
            if key in ("", "others", "cpf") or key.startswith("bonus"):
                break
            if key == "srs":
                continue
            if is_error(name):
                self.problems.add(
                    formulas.SUMMARY, row + 1, f"The name holds the error {name}."
                )
                continue
            cost = self.labelled_number(grid, row, column + 1, f"cost of {name}")
            value = self.labelled_number(
                grid, row, column + 2, f"current value of {name}"
            )
            if cost or value:
                unlisted.append(Unlisted(name, cost or Decimal(0), value or Decimal(0)))

        for row in range(len(grid)):
            if _label(grid, row, column) == "srs":
                amount = self.labelled_number(grid, row, column + 1, "SRS balance")
                if amount is not None:
                    retirement.append(Retirement("SRS", amount, None))
                    break

        for table in range(len(grid)):
            if (
                _label(grid, table, column) != "cpf"
                or _label(grid, table, column + 2) != "remarks"
            ):
                continue
            for row in range(table + 1, len(grid)):
                if _at(grid, row, column) is UNCACHED:
                    self.labelled_text(grid, row, column, "CPF account")
                    continue
                account = normalise_label(_at(grid, row, column))
                if not account or account.casefold().startswith("bonus"):
                    break
                if account.casefold() == "srs":
                    continue
                if is_blank(_at(grid, row, column + 1)):
                    self.problems.add(
                        formulas.SUMMARY,
                        row + 1,
                        f"The amount of {account} is blank.",
                    )
                amount = self.labelled_number(
                    grid, row, column + 1, f"amount of {account}"
                )
                remarks = self.labelled_text(
                    grid, row, column + 2, f"remarks for {account}"
                )
                retirement.append(
                    Retirement(
                        account,
                        amount or Decimal(0),
                        None if remarks in ("", "-") else remarks,
                    )
                )
            break
        return unlisted, retirement

    def rates(self, grid: Grid) -> tuple[list[Rate], list[tuple[int, int]]]:
        """Each pair's rate, and the (row, column) from 1 of the cells read."""
        found: dict[str, Rate] = {}
        cells = []
        for row in range(len(grid)):
            for column, value in enumerate(grid[row]):
                if not isinstance(value, str) or not _PAIR.fullmatch(value.strip()):
                    continue
                pair = value.strip()
                above = _at(grid, row - 1, column)
                cells.append((row, column + 1))
                try:
                    rate = parse_number(above, _BASE, percent=False)
                except CellError as error:
                    self.problems.add(
                        formulas.REF, row, f"The rate for {pair} {error}."
                    )
                    continue
                if rate is None or _fit(rate, _MONEY_DP) <= 0:
                    self.problems.add(
                        formulas.REF,
                        row or 1,
                        f"The rate above {pair} must be a number more than 0.",
                    )
                    continue
                kept = found.setdefault(pair, Rate(pair, _fit(rate, _MONEY_DP)))
                if kept.rate != _fit(rate, _MONEY_DP):
                    self.problems.add(
                        formulas.REF,
                        row or 1,
                        f"{pair} has the rate {fmt_units(kept.rate)} in one cell "
                        f"and {fmt_units(_fit(rate, _MONEY_DP))} in another.",
                    )
        return list(found.values()), cells


def ledger_problems(transactions: Sequence[Transaction]) -> list[Problem]:
    """What the ledger would refuse, each with the row that it refuses."""
    histories: dict[tuple[str, str], list[Transaction]] = {}
    for item in transactions:
        key = (item.market_code, _key(item.instrument_name))
        histories.setdefault(key, []).append(item)
    problems = []
    for history in histories.values():
        try:
            compute_position([ledger_txn(item) for item in history])
        except LedgerError as error:
            bad = history[error.txn_index]
            problems.append(
                Problem(
                    bad.sheet,
                    bad.row,
                    f"{bad.instrument_name}: {error.message}.",
                )
            )
    return problems


def ledger_txn(item: Transaction) -> Txn:
    """An unsaved transaction for the ledger; a split is "ratio for 1"."""
    return Txn(
        id=None,
        date=item.date,
        type=item.type,
        units=item.units,
        price=item.price,
        fees=item.fees,
        split_ratio=item.split_ratio,
        split_new=item.split_ratio,
        split_old=None if item.split_ratio is None else Decimal(1),
    )


def parse_workbook(
    data: bytes,
    today: dt.date,
    *,
    leave_out_crypto: bool = True,
    clock: Clock = time.monotonic,
) -> tuple[ParsedWorkbook | None, list[Problem]]:
    """Read the workbook. Either all of it, or None and what is wrong."""
    try:
        return _parse(data, today, Budget(clock), leave_out_crypto)
    except FileRefused as error:
        return None, [Problem("", None, str(error))]


def _parse(
    data: bytes, today: dt.date, budget: Budget, leave_out_crypto: bool
) -> tuple[ParsedWorkbook | None, list[Problem]]:
    grids = read_values(data, _REQUIRED, budget)
    reading = _Reading(today, budget, leave_out_crypto)
    for name in _REQUIRED:
        if name not in grids:
            reading.problems.add(name, None, f"The sheet {name} is missing.")

    # Summaries first: they give each instrument its spelling and details.
    for _trades, summary, market in _MARKET_SHEETS:
        budget.check()
        if summary in grids:
            reading.summary(summary, market, grids[summary])
    for trades, _summary, market in _MARKET_SHEETS:
        budget.check()
        if trades not in grids:
            continue
        before = len(reading.problems.found)
        first = len(reading.transactions)
        reading.trades(trades, market, grids[trades])
        # With a row unread, what follows from it would be a false alarm.
        if len(reading.problems.found) == before:
            # The owner's rules first: what the ledger is asked about is what
            # would be imported.
            changes = len(reading.changed)
            reading.typed_over_totals(first)
            reading.reduce_oversells(first)
            reading.changed[changes:] = sorted(
                reading.changed[changes:], key=lambda change: change.row
            )
            reading.problems.found += ledger_problems(reading.transactions[first:])

    reading.crypto_names_used_elsewhere()
    cash = reading.cash(grids[_CASH]) if _CASH in grids else []
    history, duplicates = (
        reading.history(grids[_HISTORY]) if _HISTORY in grids else ([], 0)
    )
    summary_grid = grids.get(formulas.SUMMARY, [])
    unlisted, retirement = (
        reading.balances(summary_grid) if formulas.SUMMARY in grids else ([], [])
    )
    as_of = reading.as_of(summary_grid)
    rates, rate_cells = reading.rates(grids.get(formulas.REF, []))

    if reading.problems.found:
        return None, reading.problems.listed()
    book = ParsedWorkbook(
        instruments=tuple(reading.instruments.values()),
        transactions=tuple(reading.transactions),
        cash_entries=tuple(cash),
        history=tuple(history),
        unlisted=tuple(unlisted),
        retirement=tuple(retirement),
        rates=tuple(rates),
        as_of=as_of,
        sheet_figures=tuple(reading.figures),
        formulas=(),
        skipped_rows=reading.skipped,
        history_duplicates=duplicates,
        adjustments=reading.adjustments(),
        crypto_left_out=leave_out_crypto if reading.has_crypto else None,
    )
    found = formulas.collect(data, summary_grid, rate_cells, budget)
    return replace(book, formulas=found), []
