"""The nightly copy of the database."""

import datetime as dt
import sqlite3
import stat
from contextlib import closing
from pathlib import Path

import pytest

from jobs.backup import write_backup
from setup.db import connect

DAY = dt.date(2027, 1, 1)


@pytest.fixture
def database(tmp_path: Path) -> Path:
    path = tmp_path / "portfolio.db"
    with closing(connect(path)) as conn:
        conn.execute("CREATE TABLE notes (text TEXT)")
        conn.execute("INSERT INTO notes VALUES ('kept')")
        conn.commit()
    return path


def read(path: Path) -> list[str]:
    with closing(sqlite3.connect(path)) as conn:
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        return [row[0] for row in conn.execute("SELECT text FROM notes")]


def test_it_is_a_database_of_its_own_that_only_the_owner_reads(
    database: Path, tmp_path: Path
) -> None:
    made = write_backup(database, tmp_path / "backups", DAY)
    assert made == tmp_path / "backups" / "portfolio-2027-01-01.sqlite3"
    assert stat.S_IMODE(made.stat().st_mode) == 0o600
    # One file: nothing else is needed to restore it.
    assert [p.name for p in made.parent.iterdir()] == [made.name]
    assert read(made) == ["kept"]


def test_it_holds_what_is_still_only_in_the_log(database: Path, tmp_path: Path) -> None:
    with closing(connect(database)) as writer:
        writer.execute("PRAGMA wal_autocheckpoint = 0")
        writer.execute("INSERT INTO notes VALUES ('just now')")
        writer.commit()
        made = write_backup(database, tmp_path / "backups", DAY)
    assert read(made) == ["kept", "just now"]


def test_a_second_of_the_same_day_replaces_the_first(
    database: Path, tmp_path: Path
) -> None:
    write_backup(database, tmp_path / "backups", DAY)
    with closing(connect(database)) as conn:
        conn.execute("INSERT INTO notes VALUES ('later')")
        conn.commit()
    assert read(write_backup(database, tmp_path / "backups", DAY)) == ["kept", "later"]


def test_the_newest_thirty_are_kept_and_other_files_left_alone(
    database: Path, tmp_path: Path
) -> None:
    folder = tmp_path / "backups"
    folder.mkdir()
    others = [
        "portfolio-2020-01-01.sqlite3.bak",
        "portfolio-2020-01-01.db",
        "my-portfolio-2020-01-01.sqlite3",
        "portfolio-before-import.sqlite3",
        "notes.txt",
    ]
    for name in others:
        (folder / name).write_text("mine")
    (folder / "portfolio-2019-01-01.sqlite3").mkdir()
    for days in range(35, 0, -1):
        day = DAY - dt.timedelta(days=days)
        (folder / f"portfolio-{day.isoformat()}.sqlite3").write_text("old")
    write_backup(database, folder, DAY)
    left = {p.name for p in folder.iterdir()}
    assert left >= {*others, "portfolio-2019-01-01.sqlite3"}
    kept = sorted(left - {*others, "portfolio-2019-01-01.sqlite3"})
    assert len(kept) == 30
    assert kept[0] == f"portfolio-{DAY - dt.timedelta(days=29)}.sqlite3"
    assert kept[-1] == f"portfolio-{DAY}.sqlite3"


def test_a_failed_copy_leaves_the_earlier_one(tmp_path: Path) -> None:
    folder = tmp_path / "backups"
    folder.mkdir()
    earlier = folder / "portfolio-2027-01-01.sqlite3"
    earlier.write_text("earlier")
    broken = tmp_path / "portfolio.db"
    broken.write_bytes(b"this is not a database" * 100)
    with pytest.raises(sqlite3.Error):
        write_backup(broken, folder, DAY)
    assert earlier.read_text() == "earlier"
    assert [p.name for p in folder.iterdir()] == [earlier.name]
