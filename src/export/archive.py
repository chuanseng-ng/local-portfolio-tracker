"""The sheets as CSV files, in one .zip."""

from __future__ import annotations

import csv
import io
import zipfile
from collections.abc import Sequence

from export.model import Kind, Sheet, Value
from export.values import is_number

# What makes a spreadsheet read a cell of a CSV file as a formula, with the
# full-width forms that some locales take for the same.
_FORMULA_STARTS = ("=", "+", "-", "@", "\t", "\r", "\n", "＝", "＋", "－", "＠")


def _cell(value: Value, kind: Kind) -> str:
    if value is None:
        return ""
    text = str(value)
    # A figure stays a figure, a negative one too.
    if kind in ("amount", "whole") and is_number(text):
        return text
    return "'" + text if text.startswith(_FORMULA_STARTS) else text


def _csv(sheet: Sheet) -> bytes:
    text = io.StringIO(newline="")
    writer = csv.writer(text)
    writer.writerow(sheet.headings)
    writer.writerows(
        [_cell(value, kind) for value, kind in zip(row, sheet.kinds, strict=True)]
        for row in sheet.rows
    )
    # The byte order mark tells Excel that the file is UTF-8.
    return text.getvalue().encode("utf-8-sig")


def to_zip(sheets: Sequence[Sheet]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for sheet in sheets:
            archive.writestr(sheet.file_name, _csv(sheet))
    return out.getvalue()
