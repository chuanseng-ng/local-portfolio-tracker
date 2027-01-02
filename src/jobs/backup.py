"""Dated copies of the database, the newest of them kept."""

from __future__ import annotations

import datetime as dt
import os
import re
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Literal

from setup.db import connect

# Only a file named like one of ours is ever deleted.
_NAME = re.compile(r"portfolio-\d{4}-\d{2}-\d{2}\.sqlite3", re.ASCII)


def write_backup(
    db_path: Path, backup_dir: Path, today: dt.date, keep: int = 30
) -> Path:
    """Copy the database to today's file, then drop all but the newest ``keep``.

    SQLite's own backup is used: a plain copy of the file would miss what is
    still in the write-ahead log, and could catch a write half done.
    """
    backup_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    target = backup_dir / f"portfolio-{today.isoformat()}.sqlite3"
    _copy(db_path, target)
    _rotate(backup_dir, keep)
    return target


def write_backup_before_import(
    db_path: Path, backup_dir: Path, now: dt.datetime
) -> Path:
    """Copy the database before an import deletes what it holds."""
    return write_backup_before("import", db_path, backup_dir, now)


def write_backup_before(
    reason: Literal["import", "restore"],
    db_path: Path,
    backup_dir: Path,
    now: dt.datetime,
) -> Path:
    """Copy the database before an import or a restore deletes what it holds.

    Each copy has a name of its own, which the daily backups neither replace
    nor delete.
    """
    backup_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    stem = f"before-{reason}-{now:%Y%m%d-%H%M%S}"
    target = backup_dir / f"{stem}.sqlite3"
    number = 2
    while target.exists():
        target = backup_dir / f"{stem}-{number}.sqlite3"
        number += 1
    _copy(db_path, target)
    return target


def _copy(db_path: Path, target: Path) -> None:
    # Written aside and then renamed, so that a copy cut short replaces nothing.
    part = target.with_name(f"{target.name}.part")
    part.unlink(missing_ok=True)
    # Made before SQLite opens it, so that it is never readable by others.
    os.close(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
    try:
        with (
            closing(connect(db_path)) as source,
            closing(sqlite3.connect(part)) as copy,
        ):
            source.backup(copy)
            # One file, with no log beside it to be lost when it is restored.
            copy.execute("PRAGMA journal_mode = DELETE")
        part.chmod(0o600)  # whatever the umask made of it
        part.replace(target)
    finally:
        part.unlink(missing_ok=True)


def _rotate(backup_dir: Path, keep: int) -> None:
    ours = sorted(
        (
            path
            for path in backup_dir.iterdir()
            if _NAME.fullmatch(path.name) and path.is_file() and not path.is_symlink()
        ),
        key=lambda path: path.name,
        reverse=True,
    )
    for old in ours[keep:]:
        old.unlink()
