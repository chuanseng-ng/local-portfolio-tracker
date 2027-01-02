"""Opening an uploaded export, from memory, without trusting it.

Only restore.json is unpacked, and never to disk; no name in the .zip is used
as a path. What is read here is the shape of the file alone. Whether its rows
make sense is for ``restore.service``.
"""

from __future__ import annotations

import datetime as dt
import io
import json
import zipfile
from dataclasses import dataclass
from typing import Any, NoReturn

from export import dump
from export.dump import TableDump
from setup.db import migration_names

MAX_BYTES = 10 * 1024 * 1024
# Of one export: some CSV files and restore.json.
MAX_MEMBERS = 100
MAX_UNPACKED = 128 * 1024 * 1024
MAX_JSON = 64 * 1024 * 1024
# Characters in one value. The longest is an import's list of what it changed,
# a few MB at the importer's row limits.
MAX_VALUE = 32 * 1024 * 1024
# Commas and opening brackets, each of which can take some hundred bytes of
# memory. A hundred thousand rows of prices have under a million.
MAX_ITEMS = 5_000_000
# Every database an export with a restore.json was made from has had each
# migration up to this number. Never raise it: that would refuse old exports.
_OLDEST_LEVEL = "0012"
# Far beyond any id, and far short of the last one SQLite can give.
_LAST_COUNTER = 2**53

# What zipfile can unpack a little at a time, so that a limit holds.
_COMPRESSION = (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
_ARCHIVES = (".zip", ".gz", ".tgz", ".tar", ".7z", ".rar", ".bz2", ".xz")

TOO_LARGE = "The file is larger than 10 MB."
NOT_EXPORT = (
    'This is not an export of this app. Choose the .zip from "Download as CSV files".'
)
TOO_OLD = (
    "This export was made before the app could restore one. Use a database "
    "backup instead."
)
NEWER = "This export was made by a newer version of the app. Update the app first."
UNSAFE = (
    "This .zip is not as the app made it: it holds something that will not be "
    "opened. Nothing was changed."
)


def damaged(
    table: str | None = None, row: int | None = None, what: str | None = None
) -> str:
    """Where the first fault is. ``table`` and ``what`` are the app's own words,
    never the file's."""
    if table is None:
        where = what
    else:
        where = table if row is None else f"{table}, row {row:,}"
        if what:
            where = f"{where} ({what})"
    said = "The export is damaged or was changed"
    if where:
        said = f"{said}: {where}"
    return f"{said}. Nothing was changed."


DAMAGED = damaged()


class Refused(Exception):
    """The file cannot be restored; the message says why. Nothing was changed."""


@dataclass(frozen=True)
class RestoreFile:
    exported_at: dt.datetime
    migrations: tuple[str, ...]  # of the database it was made from
    tables: dict[str, TableDump]
    sequences: dict[str, int]  # the highest id each table has given out
    # The day History cannot vouch for: empty for none, None if not said.
    unsure_day: str | None


def _unpack(data: bytes) -> bytes:
    """The bytes of restore.json."""
    if len(data) > MAX_BYTES:
        raise Refused(TOO_LARGE)
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except Exception as error:  # zipfile raises several kinds on a damaged file
        raise Refused(NOT_EXPORT) from error
    with archive:
        members = archive.infolist()
        if len(members) > MAX_MEMBERS or any(map(_unsafe, members)):
            raise Refused(UNSAFE)
        if sum(member.file_size for member in members) > MAX_UNPACKED:
            raise Refused(UNSAFE)
        found = [member for member in members if member.filename == dump.FILE_NAME]
        if not found:
            # An export always had this file; before restoring, only the CSVs.
            old = any(member.filename == "about.csv" for member in members)
            raise Refused(TOO_OLD if old else NOT_EXPORT)
        if len(found) > 1:
            raise Refused(DAMAGED)
        if found[0].file_size > MAX_JSON:
            raise Refused(UNSAFE)
        try:
            with archive.open(found[0]) as stream:
                # No more than this, whatever the directory says.
                unpacked = stream.read(MAX_JSON + 1)
        except Exception as error:
            raise Refused(DAMAGED) from error
    if len(unpacked) > MAX_JSON:
        raise Refused(UNSAFE)
    return unpacked


def _unsafe(member: zipfile.ZipInfo) -> bool:
    """Encrypted, packed in a way that is not bounded, a path that leads out of
    the archive, or an archive within it."""
    name = member.filename
    return (
        bool(member.flag_bits & 0x1)
        or member.compress_type not in _COMPRESSION
        or name.startswith("/")
        or "\\" in name
        or ":" in name
        or ".." in name.split("/")
        or name.casefold().endswith(_ARCHIVES)
    )


def _no_number(_text: str) -> NoReturn:
    raise ValueError("only whole numbers")


def _once(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    found = dict(pairs)
    if len(found) != len(pairs):
        raise ValueError("a key given twice")
    return found


def _parse(text: bytes) -> dict[str, Any]:
    if sum(text.count(mark) for mark in (b",", b"[", b"{")) > MAX_ITEMS:
        raise Refused(DAMAGED)
    try:
        found = json.loads(
            text.decode("utf-8"),
            object_pairs_hook=_once,
            parse_float=_no_number,
            parse_constant=_no_number,
        )
    except (ValueError, RecursionError) as error:
        raise Refused(DAMAGED) from error
    if not isinstance(found, dict):
        raise Refused(DAMAGED)
    return found


def _migrations(found: object) -> tuple[str, ...]:
    if not isinstance(found, list) or not all(isinstance(name, str) for name in found):
        raise Refused(DAMAGED)
    if len(set(found)) != len(found):
        raise Refused(DAMAGED)
    known = migration_names()
    if not set(found) <= set(known):
        raise Refused(NEWER)
    required = {name for name in known if name[:4] <= _OLDEST_LEVEL}
    if not found or not required <= set(found):
        raise Refused(TOO_OLD)
    return tuple(found)


def _moment(found: object) -> dt.datetime:
    if isinstance(found, str) and "T" in found:
        try:
            moment = dt.datetime.fromisoformat(found)
        except ValueError:
            pass
        else:
            if moment.tzinfo:
                return moment
    raise Refused(DAMAGED)


def _table(name: str, found: object) -> TableDump:
    if not isinstance(found, dict) or set(found) != {"columns", "rows"}:
        raise Refused(damaged(name))
    columns, rows = found["columns"], found["rows"]
    if (
        not isinstance(columns, list)
        or not all(isinstance(column, str) for column in columns)
        or len(set(columns)) != len(columns)
        or not isinstance(rows, list)
    ):
        raise Refused(damaged(name))
    for number, row in enumerate(rows, 1):
        if (
            not isinstance(row, list)
            or len(row) != len(columns)
            # Exactly these: a bool is an int to Python.
            or any(type(value) not in (str, int, type(None)) for value in row)
            or any(type(value) is str and len(value) > MAX_VALUE for value in row)
        ):
            raise Refused(damaged(name, number))
    return TableDump(columns, rows)


def _counters(found: object) -> dict[str, int]:
    if not isinstance(found, dict) or not all(
        type(value) is int and 0 <= value <= _LAST_COUNTER for value in found.values()
    ):
        raise Refused(damaged(what="its id counters are not the app's"))
    return found


def _day(found: dict[str, Any]) -> str | None:
    """A file from before exports said it has no "unsure_day" at all."""
    if "unsure_day" not in found:
        return None
    value = found["unsure_day"]
    if value is None:
        return ""
    if isinstance(value, str):
        try:
            if dt.date.fromisoformat(value).isoformat() == value:
                return value
        except ValueError:
            pass
    raise Refused(DAMAGED)


def read(data: bytes) -> RestoreFile:
    """The restore.json of an export. Raises Refused."""
    found = _parse(_unpack(data))
    if found.get("format") != dump.FORMAT:
        raise Refused(NOT_EXPORT)
    version = found.get("format_version")
    if type(version) is not int or version < 1:
        raise Refused(DAMAGED)
    # Before anything else of its shape, which may be another in a later one.
    if version > dump.FORMAT_VERSION:
        raise Refused(NEWER)
    migrations = _migrations(found.get("migrations"))
    keys = {"format", "format_version", "exported_at", "migrations", "tables"}
    tables = found.get("tables")
    # A file without counters is read: its ids go on from its last rows.
    extra = {"sequences", "unsure_day"}
    if set(found) - extra != keys or not isinstance(tables, dict):
        raise Refused(DAMAGED)
    if not set(tables) <= set(dump.RESTORE_TABLES):
        raise Refused(damaged(what="it holds a table this app does not restore"))
    return RestoreFile(
        _moment(found["exported_at"]),
        migrations,
        {name: _table(name, table) for name, table in tables.items()},
        _counters(found.get("sequences", {})),
        _day(found),
    )
