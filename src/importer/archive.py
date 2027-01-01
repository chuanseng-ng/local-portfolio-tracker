"""Opening an uploaded .xlsx, from memory, without trusting it.

The zip directory and the list of sheets are checked before openpyxl is given
the file. openpyxl reads XML through defusedxml, which is installed for that,
and the parsing here is openpyxl's own, so that both resolve the same parts.
Nothing is written to disk.
"""

from __future__ import annotations

import io
import time
import zipfile
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

from openpyxl.packaging.manifest import Manifest
from openpyxl.packaging.relationship import get_dependents
from openpyxl.packaging.workbook import WorkbookPackage
from openpyxl.reader.excel import ExcelReader
from openpyxl.worksheet._read_only import ReadOnlyWorksheet
from openpyxl.worksheet._reader import FORMULA_TAG, WorkSheetParser
from openpyxl.xml.constants import XLSM, XLSX, XLTM, XLTX
from openpyxl.xml.functions import fromstring

from importer.cells import UNCACHED

MAX_BYTES = 10 * 1024 * 1024
MAX_UNPACKED = 100 * 1024 * 1024
MAX_MEMBERS = 1000
MAX_SHEETS = 40
MAX_ROWS = 20_000
# Nothing the importer reads is further right than this.
MAX_COLUMNS = 100
MAX_SECONDS = 30
# What one part may unpack to, in MB. openpyxl builds the styles and the shared
# strings whole, in many times their size of memory.
_STYLES_MB = 2
_SHARED_STRINGS_MB = 30
_SHEET_MB = 40
_PART_MB = 10
# And how many elements: a few bytes each in a part, some hundreds each in
# memory. The importer's own 20,000 rows come nowhere near it.
_MAX_ELEMENTS = 2_000_000

# How an encrypted workbook begins, and also an old .xls.
_COMPOUND_FILE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_CONTENT_TYPES = "[Content_Types].xml"
_WORKBOOK = "xl/workbook.xml"
_WORKBOOK_RELS = "xl/_rels/workbook.xml.rels"

NOT_XLSX = "This file is not an .xlsx workbook."
PROTECTED = (
    "This file is password-protected or is an old .xls workbook. Download it as "
    ".xlsx without a password."
)
UNREADABLE = "The workbook could not be read. Download it again as .xlsx."
TOO_SLOW = "This file took too long to read."
_SHARED = "The workbook has two sheets that share one part."
_MISSING = "The workbook has a sheet whose part is missing."
_TOO_BIG = "The workbook unpacks to more than 100 MB."

# The values of each sheet's rows, by trimmed sheet name.
Grid = list[tuple[object, ...]]
Cells = dict[tuple[int, int], str]  # (row, column), from 1, to formula text
Clock = Callable[[], float]  # seconds, from anywhere, that only go forward


class FileRefused(ValueError):
    """The file as a whole cannot be imported; the message says why."""


class Budget:
    """The time one file may take to read. ``check`` is called as it is read."""

    def __init__(self, clock: Clock = time.monotonic) -> None:
        self._clock = clock
        self._end = clock() + MAX_SECONDS

    def check(self) -> None:
        if self._clock() > self._end:
            raise FileRefused(TOO_SLOW)


def _part_limit(name: str) -> int:
    """The most MB that the part of this name, case folded, may unpack to."""
    if name == "xl/styles.xml":
        return _STYLES_MB
    if name == "xl/sharedstrings.xml":
        return _SHARED_STRINGS_MB
    if name.startswith("xl/worksheets/") and name.endswith(".xml"):
        return _SHEET_MB
    return _PART_MB


def check_archive(data: bytes) -> None:
    """Refuse what is too large, is not a workbook or could do harm."""
    if len(data) > MAX_BYTES:
        raise FileRefused("The file is larger than 10 MB.")
    if data.startswith(_COMPOUND_FILE):
        raise FileRefused(PROTECTED)
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except (zipfile.BadZipFile, NotImplementedError, ValueError) as error:
        raise FileRefused(NOT_XLSX) from error
    with archive:
        _check_members(archive.infolist())
        try:
            _check_elements(archive)
            _check_sheets(archive)
        except FileRefused:
            raise
        except Exception as error:  # a damaged part, in any of many ways
            raise FileRefused(UNREADABLE) from error


def _check_members(members: list[zipfile.ZipInfo]) -> None:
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
        raise FileRefused(_TOO_BIG)
    if _WORKBOOK not in names:
        raise FileRefused(NOT_XLSX)
    for member, name in zip(members, names, strict=True):
        if member.file_size > _part_limit(name) * 1024 * 1024:
            raise FileRefused(
                f"The workbook has a part ({member.filename[:60]}) that unpacks to "
                f"more than {_part_limit(name)} MB."
            )


def _check_elements(archive: zipfile.ZipFile) -> None:
    """Counted in the bytes, before anything builds them: "<" but not "</"."""
    for member in archive.infolist():
        content = archive.read(member)
        if content.count(b"<") - content.count(b"</") > _MAX_ELEMENTS:
            raise FileRefused(
                f"The workbook has a part ({member.filename[:60]}) with too much "
                "in it to read."
            )


def _part(archive: zipfile.ZipFile, name: str, schema: Any) -> Any:
    """A part read as openpyxl reads it."""
    return schema.from_tree(fromstring(archive.read(name)))


def _check_sheets(archive: zipfile.ZipFile) -> None:
    """Every sheet has a part of its own, and reading them all is not too much.

    A few bytes of the list of sheets can make openpyxl read one part over and
    over.
    """
    types = _part(archive, _CONTENT_TYPES, Manifest)
    # openpyxl would follow a workbook kept elsewhere, past what is checked here.
    for kind in (XLSX, XLSM, XLTX, XLTM):
        if any(part.PartName != f"/{_WORKBOOK}" for part in types.findall(kind)):
            raise FileRefused(NOT_XLSX)
    sheets = _part(archive, _WORKBOOK, WorkbookPackage).sheets
    if len(sheets) > MAX_SHEETS:
        raise FileRefused(f"The workbook has more than {MAX_SHEETS} sheets.")
    relationships = get_dependents(archive, _WORKBOOK_RELS)
    by_id = relationships.to_dict()
    sizes = {member.filename: member.file_size for member in archive.infolist()}

    listed = [by_id.get(sheet.id) for sheet in sheets]
    read = Counter(rel.target for rel in listed if rel and rel.target in sizes)
    # Each time a sheet is listed, its part is read again.
    again = sum(sizes[target] * (times - 1) for target, times in read.items())
    if sum(sizes.values()) + again > MAX_UNPACKED:
        raise FileRefused(_TOO_BIG)
    named = [
        rel.target
        for rel in relationships
        if str(rel.Type).endswith(("/worksheet", "/chartsheet"))
    ]
    if any(rel is None or rel.target not in sizes for rel in listed) or any(
        target not in sizes for target in named
    ):
        raise FileRefused(_MISSING)
    if any(times > 1 for times in read.values()) or len(set(named)) < len(named):
        raise FileRefused(_SHARED)


class _Reader(ExcelReader):
    def read_chartsheet(self, sheet: Any, rel: Any) -> None:
        """A sheet that is only a chart holds nothing to import, and reading its
        drawing can take any length of time."""


def _reader(data: bytes, *, values: bool) -> ExcelReader:
    return _Reader(io.BytesIO(data), read_only=True, data_only=values, keep_links=False)


@contextmanager
def _open(
    data: bytes, budget: Budget, *, values: bool
) -> Iterator[dict[str, ReadOnlyWorksheet]]:
    reader = _reader(data, values=values)
    reader.read()
    book = reader.wb
    try:
        sheets: dict[str, ReadOnlyWorksheet] = {}
        for sheet in book.worksheets:
            budget.check()
            assert isinstance(sheet, ReadOnlyWorksheet)  # noqa: S101 - read_only
            # The size a sheet states for itself is not to be believed.
            sheet.reset_dimensions()
            sheets.setdefault(sheet.title.strip(), sheet)
        yield sheets
    finally:
        book.close()


def _too_long(name: str) -> FileRefused:
    return FileRefused(f"The sheet {name} has more than {MAX_ROWS:,} rows.")


class _ValueParser(WorkSheetParser):
    """Values, telling a formula saved without its value from a blank cell.

    openpyxl gives None for both. A formula that came to an empty string is
    saved as a string ("str") and stays None.
    """

    def parse_cell(self, element: Any) -> Any:
        cell = super().parse_cell(element)
        if (
            cell["value"] is None
            and element.get("t") != "str"
            and element.find(FORMULA_TAG) is not None
        ):
            cell["value"] = UNCACHED
        return cell


def _value_rows(sheet: Any) -> Iterator[tuple[int, list[dict[str, Any]]]]:
    """(row number, cells) of each row a sheet holds.

    openpyxl's own reading of a read-only sheet, with the parser above.
    """
    book = sheet.parent
    with sheet._get_source() as source:
        parser = _ValueParser(
            source,
            sheet._shared_strings,
            data_only=True,
            epoch=book.epoch,
            date_formats=book._date_formats,
            timedelta_formats=book._timedelta_formats,
        )
        yield from parser.parse()


def _grid(name: str, sheet: Any, keep: bool, budget: Budget) -> Grid:
    """The sheet as rows from 1, gaps filled; empty unless ``keep``."""
    blank: tuple[object, ...] = (None,) * MAX_COLUMNS
    grid: Grid = []
    expected = 1
    for number, cells in _value_rows(sheet):
        budget.check()
        if number < expected:  # out of order: openpyxl passes over it too
            continue
        if number > MAX_ROWS:
            raise _too_long(name)
        if keep:
            grid.extend([blank] * (number - expected))
            row: list[object] = list(blank)
            for cell in cells:
                if 1 <= cell["column"] <= MAX_COLUMNS:
                    row[cell["column"] - 1] = cell["value"]
            grid.append(tuple(row))
        expected = number + 1
    return grid


def read_values(
    data: bytes, wanted: tuple[str, ...], budget: Budget
) -> dict[str, Grid]:
    """The values of the wanted sheets that are there; every sheet's length is
    checked."""
    check_archive(data)
    try:
        with _open(data, budget, values=True) as sheets:
            grids: dict[str, Grid] = {}
            for name, sheet in sheets.items():
                budget.check()
                grid = _grid(name, sheet, name in wanted, budget)
                if name in wanted:
                    grids[name] = grid
            return grids
    except FileRefused:
        raise
    except Exception as error:  # openpyxl raises many kinds on a damaged file
        raise FileRefused(UNREADABLE) from error


def read_formulas(
    data: bytes, wanted: tuple[str, ...], budget: Budget
) -> dict[str, Cells]:
    """The formula text of each cell of the wanted sheets that holds one."""
    with _open(data, budget, values=False) as sheets:
        found: dict[str, Cells] = {}
        for name in wanted:
            if name not in sheets:
                continue
            cells: Cells = {}
            rows = sheets[name].iter_rows(max_row=MAX_ROWS, max_col=MAX_COLUMNS)
            for row_number, row in enumerate(rows, 1):
                budget.check()
                for column, cell in enumerate(row, 1):
                    if getattr(cell, "data_type", None) != "f":
                        continue
                    # An array formula is an object that holds its text.
                    text = getattr(cell.value, "text", cell.value)
                    if isinstance(text, str):
                        cells[row_number, column] = text
            found[name] = cells
        return found
