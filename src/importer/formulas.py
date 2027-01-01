"""The formulas that show how the sheet converts currencies and totals cash.

Their text is kept for the owner to pass on; no value is.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence

from openpyxl.utils.cell import get_column_letter

from importer.archive import Budget, Cells, FileRefused, Grid, read_formulas
from importer.cells import normalise_label
from importer.model import Formula

SUMMARY = "Portfolio Summary"
REF = "Ref"
YEARLY = "Yrly"
MAX_FORMULAS = 60
MAX_LENGTH = 500


def _summary_cells(grid: Grid, cells: Cells) -> Iterator[tuple[int, int]]:
    """The Cost and Current Value cells of each row named in column A.

    Without a row that heads those two columns, every formula of a named row.
    """
    header_row, columns = 0, set[int]()
    for number, row in enumerate(grid, 1):
        labels = [normalise_label(value).casefold() for value in row]
        if "cost" in labels and "current value" in labels:
            header_row = number
            columns = {labels.index("cost") + 1, labels.index("current value") + 1}
            break
    for row_number, column in sorted(cells):
        named = row_number <= len(grid) and normalise_label(grid[row_number - 1][0])
        if row_number > header_row and named and (not columns or column in columns):
            yield row_number, column


def collect(
    data: bytes, summary: Grid, rate_cells: Sequence[tuple[int, int]], budget: Budget
) -> tuple[Formula, ...]:
    """At most ``MAX_FORMULAS`` of them; a workbook of values yields none."""
    try:
        sheets = read_formulas(data, (SUMMARY, REF, YEARLY), budget)
    except FileRefused:  # the file's time is up
        raise
    except Exception:  # they are a help to the owner, never a reason to refuse
        return ()
    # The yearly page goes last, so that a long row there crowds nothing out.
    chosen = [(SUMMARY, at) for at in _summary_cells(summary, sheets.get(SUMMARY, {}))]
    chosen += [(REF, at) for at in rate_cells]
    chosen += [(YEARLY, at) for at in sorted(sheets.get(YEARLY, {})) if at[0] == 2]
    found = []
    for sheet, (row, column) in chosen:
        if text := sheets.get(sheet, {}).get((row, column)):
            address = f"{get_column_letter(column)}{row}"
            found.append(Formula(sheet, address, text[:MAX_LENGTH]))
    return tuple(found[:MAX_FORMULAS])
