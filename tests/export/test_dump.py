"""restore.json: the tables as stored, put in the .zip beside the CSV files."""

import io
import json
import sqlite3
import zipfile
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

import pytest
from tests.restore import filled

from export import dump, service
from export.archive import to_zip
from repository import imports
from setup.db import connect

NOW = filled.NOW


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    filled.make(tmp_path / "portfolio.db")
    with closing(connect(tmp_path / "portfolio.db")) as conn:
        yield conn


def restorable(conn: sqlite3.Connection) -> bytes:
    return service.build(conn, NOW, to_zip, restorable=True)


def restore_json(conn: sqlite3.Connection) -> dict[str, object]:
    with zipfile.ZipFile(io.BytesIO(restorable(conn))) as archive:
        data = archive.read("restore.json")
    assert data.isascii()
    found = json.loads(data)
    assert isinstance(found, dict)
    return found


def test_every_table_is_restored_or_says_why_not(conn: sqlite3.Connection) -> None:
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' "
        "AND name NOT LIKE 'sqlite_%'"
    )
    found = {row["name"] for row in rows}
    assert found == set(dump.RESTORE_TABLES) | set(dump.NOT_RESTORED)
    assert not set(dump.RESTORE_TABLES) & set(dump.NOT_RESTORED)
    assert all(dump.NOT_RESTORED.values())


def test_a_restore_deletes_every_table_it_writes() -> None:
    # All but the markets, which deleting everything keeps: a restore empties
    # that table itself.
    assert set(dump.RESTORE_TABLES) - {"markets"} <= set(imports._DATA_TABLES)


def test_each_table_comes_after_what_it_refers_to(conn: sqlite3.Connection) -> None:
    order = list(dump.RESTORE_TABLES)
    for table in order:
        for key in conn.execute(f"PRAGMA foreign_key_list({table})"):
            if key["table"] not in dump.NOT_RESTORED:
                assert order.index(key["table"]) < order.index(table), table


def test_the_zip_holds_the_tables_as_stored(conn: sqlite3.Connection) -> None:
    found = restore_json(conn)
    assert found["format"] == "local-portfolio-tracker"
    assert found["format_version"] == 1
    assert found["exported_at"] == "2027-01-02T09:30:05+08:00"
    migrations = found["migrations"]
    assert isinstance(migrations, list)
    assert migrations[0] == "0001_initial.sql"
    assert migrations == sorted(migrations)
    tables = found["tables"]
    assert isinstance(tables, dict)
    assert list(tables) == list(dump.RESTORE_TABLES)
    for name, table in tables.items():
        columns = {row["name"] for row in conn.execute(f"PRAGMA table_info({name})")}
        # In an order of their own: a database may have had its migrations in
        # another order than a new one does.
        assert table["columns"] == sorted(columns), name
        stored = conn.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0]  # noqa: S608
        assert stored > 0, name
        assert len(table["rows"]) == stored, name

    def column(table: str, name: str) -> list[object]:
        at = tables[table]["columns"].index(name)
        return [row[at] for row in tables[table]["rows"]]

    assert column("cash_entries", "remarks")[1:] == list(filled.AWKWARD_TEXTS)
    assert column("transactions", "price")[:3] == ["999999999999.999999", "0", "0E-8"]
    assert column("instruments", "sector") == ["", None, None]
    assert column("instruments", "id") == [3, 5, 9]
    assert column("fx_rates", "pair") == ["TWD-SGD", "USD-SGD"]
    assert column("import_sheet_figures", "row") == [9, 2, 3]


def test_the_csv_files_are_as_they_were(conn: sqlite3.Connection) -> None:
    plain = to_zip(service.collect(conn, NOW))
    with zipfile.ZipFile(io.BytesIO(plain)) as before:
        expected = {name: before.read(name) for name in before.namelist()}
    with zipfile.ZipFile(io.BytesIO(restorable(conn))) as after:
        assert after.namelist() == [*expected, "restore.json"]
        for name, data in expected.items():
            if name != "about.csv":
                assert after.read(name) == data, name
        assert after.getinfo("restore.json").compress_type == zipfile.ZIP_DEFLATED
    assert not conn.in_transaction


def test_the_about_sheet_says_what_can_be_read_back(conn: sqlite3.Connection) -> None:
    about = service.collect(conn, NOW)[0]
    lines = {str(key): str(value) for key, value in about.rows}
    assert "restore.json" in lines["Restoring"]
    assert "cannot read this workbook" in lines["Restoring"]
    assert "restore.json" in lines["Left out"]
    assert "the log of price refreshes" not in lines["Restoring"]


def test_the_sheets_and_the_dump_are_of_one_moment(
    conn: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    read = dump.tables

    def after_a_change(found: sqlite3.Connection) -> dict[str, dump.TableDump]:
        with closing(connect(tmp_path / "portfolio.db")) as other:
            filled.put(other, "snapshot_skips", date="2027-01-02", currencies="USD")
            other.commit()
        return read(found)

    monkeypatch.setattr(dump, "tables", after_a_change)
    found = restore_json(conn)
    tables = found["tables"]
    assert isinstance(tables, dict)
    assert len(tables["snapshot_skips"]["rows"]) == 1
