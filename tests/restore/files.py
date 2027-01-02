"""Exports of the filled database, and ways to spoil them."""

from __future__ import annotations

import io
import json
import sqlite3
import zipfile
from collections.abc import Callable, Mapping
from contextlib import closing
from pathlib import Path
from typing import Any

from tests.restore import filled

from export import service
from export.archive import to_zip
from setup.db import connect

Document = dict[str, Any]


def export(conn: sqlite3.Connection) -> bytes:
    """The .zip that "Download as CSV files" gives."""
    return service.build(conn, filled.NOW, to_zip, restorable=True)


def export_of(path: Path) -> bytes:
    with closing(connect(path)) as conn:
        return export(conn)


def members(data: bytes) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        return {name: archive.read(name) for name in archive.namelist()}


def zipped(
    files: Mapping[str, bytes], compression: int = zipfile.ZIP_DEFLATED
) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", compression) as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return out.getvalue()


def holding(restore_json: bytes) -> bytes:
    """A .zip of just that restore.json."""
    return zipped({"restore.json": restore_json})


def document(data: bytes) -> Document:
    found: Document = json.loads(members(data)["restore.json"])
    return found


def changed(data: bytes, change: Callable[[Document], object]) -> bytes:
    """The export with its restore.json changed."""
    found = document(data)
    change(found)
    return holding(json.dumps(found).encode())


def cell(found: Document, table: str, row: int, column: str, value: object) -> None:
    """Change one value; rows count from 1."""
    at = found["tables"][table]["columns"].index(column)
    found["tables"][table]["rows"][row - 1][at] = value
