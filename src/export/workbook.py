"""The sheets as one .xlsx workbook."""

from __future__ import annotations

import io
import os
import re
import threading
from collections.abc import Sequence
from contextlib import suppress

from openpyxl import Workbook
from openpyxl.cell.cell import Cell
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter
from openpyxl.worksheet import _writer

from export.model import Kind, Sheet, Value
from export.values import as_date, as_number

# What XML, and so a workbook, cannot hold.
_UNWRITABLE = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")
_BOLD = Font(bold=True)
_MIN_WIDTH, _MAX_WIDTH = 12, 60
# openpyxl keeps one list of its temporary files for the whole process.
_WRITING = threading.Lock()


def _put_text(cell: Cell, text: str) -> None:
    cell.value = _UNWRITABLE.sub("�", text)
    # Never a formula or an error code, whatever it begins with.
    cell.data_type = "s"


def _put(cell: Cell, value: Value, kind: Kind) -> None:
    if value is None:
        return
    if kind == "whole" and isinstance(value, int):
        cell.value = value
        return
    text = str(value)
    if kind == "amount" and (number := as_number(text)) is not None:
        cell.value = number
    elif kind == "date" and (day := as_date(text)) is not None:
        cell.value = day
        cell.number_format = "yyyy-mm-dd"
    else:
        _put_text(cell, text)


def _width(sheet: Sheet, index: int) -> int:
    longest = max(
        (len(str(row[index])) for row in sheet.rows if row[index] is not None),
        default=0,
    )
    longest = max(longest, len(sheet.headings[index]))
    return min(max(longest + 2, _MIN_WIDTH), _MAX_WIDTH)


def _save(book: Workbook) -> bytes:
    """The workbook's bytes, leaving no file behind.

    openpyxl writes each sheet through a temporary file. It removes it once the
    sheet is in the workbook, but after a failure only when the process ends.
    """
    out = io.BytesIO()
    with _WRITING:
        try:
            book.save(out)
        finally:
            for path in list(_writer.ALL_TEMP_FILES):
                with suppress(FileNotFoundError):
                    os.remove(path)
                _writer.ALL_TEMP_FILES.remove(path)
    return out.getvalue()


def to_xlsx(sheets: Sequence[Sheet]) -> bytes:
    book = Workbook()
    book.remove(book.worksheets[0])
    for sheet in sheets:
        page = book.create_sheet(sheet.name)
        for column, heading in enumerate(sheet.headings, 1):
            if heading:
                cell = page.cell(1, column)
                _put_text(cell, heading)
                cell.font = _BOLD
            letter = get_column_letter(column)
            page.column_dimensions[letter].width = _width(sheet, column - 1)
        for number, row in enumerate(sheet.rows, 2):
            for column, (value, kind) in enumerate(
                zip(row, sheet.kinds, strict=True), 1
            ):
                _put(page.cell(number, column), value, kind)
        page.freeze_panes = "A2"
    return _save(book)
