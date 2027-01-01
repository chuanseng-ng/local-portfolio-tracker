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
from importer.model import Adjustment
from repository import imports, markets, transactions
from repository.imports import StoredFigure

Field = Literal["units", "cost", "realised", "dividends"]
Scope = Literal["instrument", "transaction"]

_INSTRUMENT_FIELDS: tuple[Field, ...] = ("units", "cost", "realised", "dividends")
_TOTAL_FIELDS: tuple[Field, ...] = ("cost", "realised", "dividends")
# The adjustments that change what a row and those after it come to, and the
# only figures that they can change.
_EXPLAINING = ("sell_reduced", "running_total_typed_over")
_EXPLAINABLE: tuple[Field, ...] = ("units", "cost", "realised")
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
    # Of a transaction row, "realised" is the gain of that sale and "dividends"
    # the amount of that dividend, not running figures.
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
    # It differs, and would not but for figures that an adjustment explains.
    explained: bool

    @property
    def matched(self) -> bool:
        return _agrees(self.field, self.app, self.sheet_value)


@dataclass(frozen=True)
class Changed:
    """An instrument the import changed, and how it differs because of it."""

    name: str
    adjustments: tuple[Adjustment, ...]
    differences: tuple[Difference, ...]  # of its summary row, explained
    parted: Difference | None  # its first row with an explained difference


@dataclass(frozen=True)
class ReconcileReport:
    compared: int  # figures, of instruments and of transaction rows
    matched: int
    differences: tuple[Difference, ...]  # of instruments, unexplained
    not_available: int  # figures the sheet did not give
    # Where each instrument first parts from the sheet for no known reason, by
    # instrument id.
    first_divergence: Mapping[int, Difference]
    instruments_compared: int
    instruments_not_compared: int  # the sheet gave no figure at all for them
    rows_compared: int
    totals: tuple[Total, ...]  # over every instrument compared
    # Instruments with an adjustment of a row, by instrument id.
    changed: Mapping[int, Changed]
    explained: int  # figures that differ because of an adjustment

    @property
    def unexplained(self) -> int:
        return self.compared - self.matched - self.explained

    @property
    def differing_totals(self) -> tuple[Total, ...]:
        return tuple(t for t in self.totals if not t.matched and not t.explained)

    @property
    def matches(self) -> bool:
        return not self.unexplained and not self.differing_totals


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
    explained: set[tuple[int, Field]],
) -> tuple[Total, ...]:
    found = []
    for market in markets.list_markets(conn):
        own = [pair for pair in summaries if pair[0].market_code == market.code]
        if not own:
            continue
        for field in _TOTAL_FIELDS:
            pairs = [
                (figure.instrument_id, getattr(position, field), value)
                for figure, position in own
                if (value := getattr(figure, field)) is not None
            ]
            app = sum((app for _, app, _ in pairs), Decimal(0))
            sheet_value = sum((value for _, _, value in pairs), Decimal(0))
            # What the difference would be without the explained figures.
            rest = sum(
                (a - v for key, a, v in pairs if (key, field) not in explained),
                Decimal(0),
            )
            found.append(
                Total(
                    market.code,
                    field,
                    app,
                    sheet_value,
                    len(own) - len(pairs),
                    not _agrees(field, app, sheet_value)
                    and _agrees(field, rest, Decimal(0)),
                )
            )
    return tuple(found)


def reconcile(conn: sqlite3.Connection, run_id: int) -> ReconcileReport:
    """Compare every figure the import kept. LookupError for an unknown run."""
    run = imports.get_run(conn, run_id)
    if run is None:
        raise LookupError(f"No import run {run_id}")
    figures = imports.figures_for_run(conn, run_id)

    # Each instrument's position now, and after each of its transactions; what
    # each sale gained and each dividend paid.
    positions: dict[int, Position] = {}
    after: dict[int, Position] = {}
    amounts: dict[int, tuple[Field, Decimal]] = {}
    order: dict[int, tuple[date, int]] = {}

    def replay(instrument_id: int) -> Position:
        if instrument_id not in positions:
            history = transactions.list_for_instrument(conn, instrument_id)
            position = compute_position([])
            for txn in history:  # in ledger order
                before, position = position, apply(position, txn)
                assert txn.id is not None  # noqa: S101 - it is a saved one
                after[txn.id] = position
                order[txn.id] = (txn.date, txn.id)
                if txn.type == "Sell":
                    amounts[txn.id] = "realised", position.realised - before.realised
                elif txn.type == "Div":
                    amounts[txn.id] = "dividends", position.dividends - before.dividends
            positions[instrument_id] = position
        return positions[instrument_id]

    # Each adjustment is found by its sheet and row, among the rows imported.
    at_row: dict[tuple[str, int], list[Adjustment]] = {}
    for change in run.adjustments:
        if change.kind in _EXPLAINING:
            at_row.setdefault((change.sheet, change.row), []).append(change)
    adjusted: dict[int, list[Adjustment]] = {}
    # From where in its history an instrument's figures are explained.
    since: dict[int, tuple[date, int]] = {}
    for figure in figures:
        changes = at_row.get((figure.sheet, figure.row))
        if figure.kind != "transaction" or not changes:
            continue
        replay(figure.instrument_id)
        place = order.get(figure.transaction_id or 0)
        if place is None:  # deleted since: it explains nothing now
            continue
        adjusted.setdefault(figure.instrument_id, []).extend(changes)
        since[figure.instrument_id] = min(place, since.get(figure.instrument_id, place))

    compared = matched = not_available = rows_compared = explained = 0
    names: dict[int, str] = {}
    differences: list[Difference] = []
    explained_differences: list[Difference] = []
    explained_figures: set[tuple[int, Field]] = set()
    summaries: list[tuple[StoredFigure, Position]] = []
    seen: dict[int, bool] = {}  # whether anything of an instrument was compared
    # The earliest row that differs, unexplained and explained.
    parted: tuple[
        dict[int, tuple[tuple[date, int], Difference]],
        dict[int, tuple[tuple[date, int], Difference]],
    ] = ({}, {})

    for figure in figures:
        key = figure.instrument_id
        position = replay(key)
        names[key] = figure.name
        # Each figure that can be compared: the field, ours and the sheet's.
        pairs: list[tuple[Field, Decimal, Decimal | None]]
        place = None
        if figure.kind == "transaction":
            row_position = after.get(figure.transaction_id or 0)
            if row_position is None:  # deleted since
                continue
            assert figure.transaction_id is not None  # noqa: S101 - found above
            place = order[figure.transaction_id]
            pairs = [
                ("units", row_position.units, figure.units),
                ("cost", row_position.cost, figure.cost),
            ]
            # The sheet keeps a sale's gain and a dividend's amount in one column.
            if amount := amounts.get(figure.transaction_id):
                pairs.append((*amount, figure.realised))
        else:
            summaries.append((figure, position))
            pairs = [
                (field, getattr(position, field), getattr(figure, field))
                for field in _INSTRUMENT_FIELDS
            ]
        from_adjusted = key in since and (place is None or place >= since[key])

        wrong: tuple[list[Difference], list[Difference]] = ([], [])
        available = 0
        for field, app, sheet_value in pairs:
            if sheet_value is None:
                not_available += 1
                continue
            available += 1
            if _agrees(field, app, sheet_value):
                matched += 1
                continue
            known = from_adjusted and field in _EXPLAINABLE
            wrong[known].append(_difference(figure, field, app, sheet_value))
        compared += available
        explained += len(wrong[True])
        seen[key] = seen.get(key, False) or bool(available)

        if place is None:
            differences += wrong[False]
            explained_differences += wrong[True]
            explained_figures |= {(key, item.field) for item in wrong[True]}
        else:
            rows_compared += bool(available)
            for found, items in zip(parted, wrong, strict=True):
                if items and (key not in found or place < found[key][0]):
                    found[key] = (place, items[0])

    first, first_explained = (
        {key: value[1] for key, value in found.items()} for found in parted
    )
    changed = {
        key: Changed(
            names[key],
            tuple(changes),
            tuple(d for d in explained_differences if d.instrument_id == key),
            first_explained.get(key),
        )
        for key, changes in adjusted.items()
    }
    return ReconcileReport(
        compared=compared,
        matched=matched,
        differences=tuple(differences),
        not_available=not_available,
        first_divergence=first,
        instruments_compared=sum(seen[f.instrument_id] for f, _ in summaries),
        instruments_not_compared=sum(not any_ for any_ in seen.values()),
        rows_compared=rows_compared,
        totals=_totals(
            conn,
            [pair for pair in summaries if seen[pair[0].instrument_id]],
            explained_figures,
        ),
        changed=changed,
        explained=explained,
    )
