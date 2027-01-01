"""The app's recalculated figures beside those the spreadsheet had worked out.

Compares what the database holds now, so a change made since the import shows.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Literal

from domain.ledger import Position, apply, compute_position
from repository import imports, markets, transactions
from repository.imports import StoredFigure

Field = Literal["units", "cost", "realised", "dividends"]
Scope = Literal["instrument", "transaction"]

_INSTRUMENT_FIELDS: tuple[Field, ...] = ("units", "cost", "realised", "dividends")
_ROW_FIELDS: tuple[Field, ...] = ("units", "cost")
_TOTAL_FIELDS: tuple[Field, ...] = ("cost", "realised", "dividends")
UNITS_TOLERANCE = Decimal("0.000001")
MONEY_TOLERANCE = Decimal("0.005")


def _agrees(field: Field, app: Decimal, sheet_value: Decimal) -> bool:
    allowed = UNITS_TOLERANCE if field == "units" else MONEY_TOLERANCE
    return abs(app - sheet_value) <= allowed


@dataclass(frozen=True)
class Difference:
    scope: Scope
    market: str
    name: str
    sheet: str
    row: int
    field: Field
    app: Decimal
    sheet_value: Decimal
    instrument_id: int


@dataclass(frozen=True)
class Total:
    """One market's sum over the instruments the sheet gave this figure for."""

    market: str
    field: Field
    app: Decimal
    sheet_value: Decimal
    left_out: int  # instruments whose figure was not available

    @property
    def matched(self) -> bool:
        return _agrees(self.field, self.app, self.sheet_value)


@dataclass(frozen=True)
class ReconcileReport:
    compared: int  # figures, of instruments and of transaction rows
    matched: int
    differences: tuple[Difference, ...]  # of instruments
    not_available: int  # figures the sheet did not give
    # Where each instrument first parts from the sheet, by instrument id.
    first_divergence: Mapping[int, Difference]
    instruments_compared: int
    rows_compared: int
    totals: tuple[Total, ...]

    @property
    def matches(self) -> bool:
        return self.compared == self.matched


def _difference(
    figure: StoredFigure, field: Field, app: Decimal, sheet_value: Decimal
) -> Difference:
    return Difference(
        figure.kind,
        figure.market_code,
        figure.name,
        figure.sheet,
        figure.row,
        field,
        app,
        sheet_value,
        figure.instrument_id,
    )


def _totals(
    conn: sqlite3.Connection,
    summaries: Sequence[tuple[StoredFigure, Position]],
) -> tuple[Total, ...]:
    found = []
    for market in markets.list_markets(conn):
        own = [pair for pair in summaries if pair[0].market_code == market.code]
        if not own:
            continue
        for field in _TOTAL_FIELDS:
            pairs = [
                (getattr(position, field), value)
                for figure, position in own
                if (value := getattr(figure, field)) is not None
            ]
            found.append(
                Total(
                    market.code,
                    field,
                    sum((app for app, _ in pairs), Decimal(0)),
                    sum((value for _, value in pairs), Decimal(0)),
                    len(own) - len(pairs),
                )
            )
    return tuple(found)


def reconcile(conn: sqlite3.Connection, run_id: int) -> ReconcileReport:
    """Compare every figure the import kept. LookupError for an unknown run."""
    if imports.get_run(conn, run_id) is None:
        raise LookupError(f"No import run {run_id}")

    # Each instrument's position now, and after each of its transactions.
    positions: dict[int, Position] = {}
    after: dict[int, Position] = {}
    order: dict[int, tuple[date, int]] = {}

    def replay(instrument_id: int) -> Position:
        if instrument_id not in positions:
            history = transactions.list_for_instrument(conn, instrument_id)
            position = compute_position([])
            for txn in history:  # in ledger order
                position = apply(position, txn)
                assert txn.id is not None  # noqa: S101 - it is a saved one
                after[txn.id] = position
                order[txn.id] = (txn.date, txn.id)
            positions[instrument_id] = position
        return positions[instrument_id]

    compared = matched = not_available = rows_compared = 0
    differences: list[Difference] = []
    summaries: list[tuple[StoredFigure, Position]] = []
    diverged: dict[int, tuple[tuple[date, int], Difference]] = {}

    for figure in imports.figures_for_run(conn, run_id):
        position = replay(figure.instrument_id)
        if figure.kind == "transaction":
            row_position = after.get(figure.transaction_id or 0)
            if row_position is None:  # deleted since
                continue
            position, fields = row_position, _ROW_FIELDS
        else:
            fields = _INSTRUMENT_FIELDS
            summaries.append((figure, position))

        wrong: list[Difference] = []
        available = 0
        for field in fields:
            sheet_value: Decimal | None = getattr(figure, field)
            if sheet_value is None:
                not_available += 1
                continue
            available += 1
            app: Decimal = getattr(position, field)
            if _agrees(field, app, sheet_value):
                matched += 1
            else:
                wrong.append(_difference(figure, field, app, sheet_value))
        compared += available

        if figure.kind == "instrument":
            differences += wrong
        else:
            rows_compared += bool(available)
            if wrong:
                assert figure.transaction_id is not None  # noqa: S101 - found above
                at = order[figure.transaction_id]
                earliest = diverged.get(figure.instrument_id)
                if earliest is None or at < earliest[0]:
                    diverged[figure.instrument_id] = (at, wrong[0])

    return ReconcileReport(
        compared=compared,
        matched=matched,
        differences=tuple(differences),
        not_available=not_available,
        first_divergence={key: value[1] for key, value in diverged.items()},
        instruments_compared=len(summaries),
        rows_compared=rows_compared,
        totals=_totals(conn, summaries),
    )
