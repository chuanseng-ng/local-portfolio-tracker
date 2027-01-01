"""Opening an uploaded .xlsx, from memory, without trusting it.

The zip directory is checked before openpyxl sees a byte. openpyxl reads XML
through defusedxml, which is installed for that. Nothing is written to disk.
"""

from __future__ import annotations

import io
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager

from openpyxl import load_workbook
from openpyxl.worksheet._read_only import ReadOnlyWorksheet

MAX_BYTES = 10 * 1024 * 1024
MAX_UNPACKED = 100 * 1024 * 1024
MAX_MEMBERS = 1000
MAX_SHEETS = 40
MAX_ROWS = 20_000
# Nothing the importer reads is further right than this.
MAX_COLUMNS = 100

# How an encrypted workbook begins, and also an old .xls.
_COMPOUND_FILE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"

NOT_XLSX = "This file is not an .xlsx workbook."
PROTECTED = (
    "This file is password-protected or is an old .xls workbook. Download it as "
    ".xlsx without a password."
)
UNREADABLE = "The workbook could not be read. Download it again as .xlsx."

# The values of each sheet's rows, by trimmed sheet name.
Grid = list[tuple[object, ...]]
Cells = dict[tuple[int, int], str]  # (row, column), from 1, to formula text


class FileRefused(ValueError):
    """The file as a whole cannot be imported; the message says why."""


def check_archive(data: bytes) -> None:
    """Refuse what is too large, is not a workbook or could do harm."""
    if len(data) > MAX_BYTES:
        raise FileRefused("The file is larger than 10 MB.")
    if data.startswith(_COMPOUND_FILE):
        raise FileRefused(PROTECTED)
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            members = archive.infolist()
    except (zipfile.BadZipFile, NotImplementedError, ValueError) as error:
        raise FileRefused(NOT_XLSX) from error
    if len(members) > MAX_MEMBERS:
        raise FileRefused("The workbook has too many parts inside it.")
    if any(member.flag_bits & 0x1 for member in members):
        raise FileRefused(PROTECTED)
    names = [member.filename.casefold() for member in members]
    if any(name.endswith("vbaproject.bin") for name in names):
        raise FileRefused(
            "This workbook contains macros. Download it as .xlsx without macros."
        )
    # zipfile reads no more of a member than the directory says it holds.
    if sum(member.file_size for member in members) > MAX_UNPACKED:
        raise FileRefused("The workbook unpacks to more than 100 MB.")
    if "xl/workbook.xml" not in names:
        raise FileRefused(NOT_XLSX)


@contextmanager
def _open(data: bytes, *, values: bool) -> Iterator[dict[str, ReadOnlyWorksheet]]:
    book = load_workbook(
        io.BytesIO(data), read_only=True, data_only=values, keep_links=False
    )
    try:
        if len(book.sheetnames) > MAX_SHEETS:
            raise FileRefused(f"The workbook has more than {MAX_SHEETS} sheets.")
        sheets: dict[str, ReadOnlyWorksheet] = {}
        for sheet in book.worksheets:
            assert isinstance(sheet, ReadOnlyWorksheet)  # noqa: S101 - read_only
            # The size a sheet states for itself is not to be believed.
            sheet.reset_dimensions()
            sheets.setdefault(sheet.title.strip(), sheet)
        yield sheets
    finally:
        book.close()


def _too_long(name: str) -> FileRefused:
    return FileRefused(f"The sheet {name} has more than {MAX_ROWS:,} rows.")


def read_values(data: bytes, wanted: tuple[str, ...]) -> dict[str, Grid]:
    """The values of the wanted sheets that are there; every sheet's length is
    checked."""
    check_archive(data)
    try:
        with _open(data, values=True) as sheets:
            grids: dict[str, Grid] = {}
            for name, sheet in sheets.items():
                grid: Grid = []
                rows = sheet.iter_rows(max_col=MAX_COLUMNS, values_only=True)
                for number, row in enumerate(rows, 1):
                    if number > MAX_ROWS:
                        raise _too_long(name)
                    if name in wanted:
                        grid.append(row)
                if name in wanted:
                    grids[name] = grid
            return grids
    except FileRefused:
        raise
    except Exception as error:  # openpyxl raises many kinds on a damaged file
        raise FileRefused(UNREADABLE) from error


def read_formulas(data: bytes, wanted: tuple[str, ...]) -> dict[str, Cells]:
    """The formula text of each cell of the wanted sheets that holds one."""
    with _open(data, values=False) as sheets:
        found: dict[str, Cells] = {}
        for name in wanted:
            if name not in sheets:
                continue
            cells: Cells = {}
            rows = sheets[name].iter_rows(max_row=MAX_ROWS, max_col=MAX_COLUMNS)
            for row_number, row in enumerate(rows, 1):
                for column, cell in enumerate(row, 1):
                    if getattr(cell, "data_type", None) != "f":
                        continue
                    # An array formula is an object that holds its text.
                    text = getattr(cell.value, "text", cell.value)
                    if isinstance(text, str):
                        cells[row_number, column] = text
            found[name] = cells
        return found
