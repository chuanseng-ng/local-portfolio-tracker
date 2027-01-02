"""Checking an export in a scratch database, and putting it in place."""

import json
import sqlite3
from collections.abc import Iterator, Sequence
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from tests.importer import workbook
from tests.restore import files, filled

import setup.db
from domain.reconcile import reconcile
from export import dump
from importer import service as importer
from importer.parser import parse_workbook
from main import create_app
from restore import reader, service
from restore.reader import Refused, read
from setup.config import Config
from setup.db import DB_FILENAME, connect, migrate

Export = bytes


@pytest.fixture
def source(tmp_path: Path) -> Path:
    path = tmp_path / "source.db"
    filled.make(path)
    return path


@pytest.fixture
def export(source: Path) -> Export:
    return files.export_of(source)


@pytest.fixture
def target(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    """A new database, as a first start leaves it."""
    filled.empty(tmp_path / "target.db")
    with closing(connect(tmp_path / "target.db")) as conn:
        yield conn


def restore(conn: sqlite3.Connection, data: bytes) -> dict[str, int]:
    with closing(service.prepare(read(data))) as prepared:
        return service.restore(conn, prepared)


def contents(conn: sqlite3.Connection) -> dict[str, dump.TableDump]:
    return dump.tables(conn)


def same_files(first: bytes, second: bytes) -> None:
    """Member by member: a zip's headers hold the real time."""
    before, after = files.members(first), files.members(second)
    assert list(before) == list(after)
    for name, data in before.items():
        assert after[name] == data, name


# --- the round trip ----------------------------------------------------------


def test_what_comes_back_is_what_went_out(
    source: Path, export: Export, target: sqlite3.Connection
) -> None:
    counts = restore(target, export)
    with closing(connect(source)) as conn:
        assert contents(target) == contents(conn)
    assert counts["transactions"] == 5
    assert counts["import_sheet_figures"] == 3
    assert counts["cash_entries"] == 1 + len(filled.AWKWARD_TEXTS)
    same_files(export, files.export(target))
    assert not target.in_transaction


def test_text_and_missing_values_come_back_as_they_were(
    export: Export, target: sqlite3.Connection
) -> None:
    restore(target, export)
    rows = target.execute(
        "SELECT remarks, related_asset FROM cash_entries WHERE id >= 10 ORDER BY id"
    ).fetchall()
    assert [row["remarks"] for row in rows] == list(filled.AWKWARD_TEXTS)
    assert [row["related_asset"] for row in rows][:2] == ["", None]
    found = target.execute("SELECT price FROM transactions ORDER BY id").fetchall()
    assert [row[0] for row in found][:3] == ["999999999999.999999", "0", "0E-8"]


def test_the_demo_portfolio_round_trips(
    config: Config, target: sqlite3.Connection
) -> None:
    create_app(replace(config, demo=True))
    export = files.export_of(config.data_dir / DB_FILENAME)
    assert restore(target, export)["transactions"] > 50
    same_files(export, files.export(target))


def test_an_imported_workbook_round_trips_with_its_report(
    tmp_path: Path, target: sqlite3.Connection
) -> None:
    path = tmp_path / "imported.db"
    filled.empty(path)
    parsed, problems = parse_workbook(
        workbook.build(), filled.NOW.date(), leave_out_crypto=True
    )
    assert parsed, problems
    with closing(connect(path)) as conn:
        run_id = importer.run_import(conn, parsed, "portfolio.xlsx", filled.NOW)
        report = reconcile(conn, run_id)
    export = files.export_of(path)
    restore(target, export)
    assert reconcile(target, run_id) == report
    same_files(export, files.export(target))


def test_it_replaces_whatever_is_there_and_never_merges(
    export: Export, target: sqlite3.Connection
) -> None:
    # Nothing the app calls data, but rates and history all the same.
    filled.put(target, "fx_rates", pair="EUR-SGD", date="2026-01-01", rate="1.4")
    filled.put(target, "snapshot_skips", date="2026-01-01", currencies="USD")
    filled.put(
        target, "instruments", id=1, name="Only here", market_code="SGD",
        category="Growth",
    )  # fmt: skip
    filled.put(target, "undo_entries", token="t", payload="{}")
    filled.put(target, "feed_runs", started_at="2026-01-01T00:00:00", kind="manual")
    filled.put(target, "form_submissions", id="sent-before-this", result_url="/")
    target.commit()
    restore(target, export)
    same_files(export, files.export(target))
    assert target.execute("SELECT COUNT(*) FROM undo_entries").fetchone()[0] == 0
    # A form sent before is still known.
    sent = target.execute("SELECT COUNT(*) FROM form_submissions").fetchone()[0]
    assert sent == 1


def test_a_used_id_is_still_never_used_again(
    export: Export, target: sqlite3.Connection
) -> None:
    restore(target, export)
    cursor = target.execute(
        "INSERT INTO transactions (date, type, instrument_id, units, price) "
        "VALUES ('2027-01-01', 'Buy', 3, '1', '1')"
    )
    assert cursor.lastrowid == 21  # the entry that was id 20 is long deleted


# --- an export made at an earlier level --------------------------------------


def _newer_app(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, statements: str
) -> None:
    """The app with one more migration than it has."""
    folder = tmp_path / "migrations"
    folder.mkdir()
    for path in setup.db.MIGRATIONS_DIR.glob("*.sql"):
        (folder / path.name).write_bytes(path.read_bytes())
    (folder / "0099_later.sql").write_text(statements, "utf-8")
    monkeypatch.setattr(setup.db, "MIGRATIONS_DIR", folder)


def test_an_older_export_is_upgraded_as_a_database_would_be(
    tmp_path: Path, export: Export, monkeypatch: pytest.MonkeyPatch
) -> None:
    _newer_app(
        tmp_path,
        monkeypatch,
        "ALTER TABLE instruments ADD COLUMN note TEXT;\n"
        "UPDATE instruments SET note = 'seen ' || id;\n",
    )
    path = tmp_path / "newer.db"
    filled.empty(path)
    with closing(connect(path)) as conn:
        restore(conn, export)
        notes = conn.execute("SELECT note FROM instruments ORDER BY id").fetchall()
        assert [row[0] for row in notes] == ["seen 3", "seen 5", "seen 9"]


def test_a_migration_the_rows_break_is_a_refusal(
    tmp_path: Path, export: Export, monkeypatch: pytest.MonkeyPatch
) -> None:
    _newer_app(
        tmp_path,
        monkeypatch,
        "CREATE UNIQUE INDEX one_each ON prices (instrument_id);\n",
    )
    with pytest.raises(Refused, match="Nothing was changed"):
        service.prepare(read(export))


def test_the_first_version_of_the_file_still_restores(
    target: sqlite3.Connection,
) -> None:
    """A small version 1 file, kept as it was written."""
    data = (Path(__file__).parent / "version1-restore.json").read_bytes()
    counts = restore(target, files.holding(data))
    assert counts["instruments"] == 1
    assert counts["transactions"] == 1
    assert counts["snapshots"] == 1
    name = target.execute("SELECT name FROM instruments").fetchone()[0]
    assert name == "Orchid Bank"
    assert target.execute("SELECT scope FROM snapshots").fetchone()[0] == "all"


# --- refusals ----------------------------------------------------------------


def _table(found: files.Document, name: str) -> Any:
    return found["tables"][name]


def _set(table: str, row: int, column: str, value: object) -> Any:
    return lambda found: files.cell(found, table, row, column, value)


def _again(table: str) -> Any:
    def twice(found: files.Document) -> None:
        rows = _table(found, table)["rows"]
        rows.append(list(rows[0]))

    return twice


def _without_column(found: files.Document) -> None:
    table = _table(found, "prices")
    at = table["columns"].index("source")
    del table["columns"][at]
    for row in table["rows"]:
        del row[at]


def _with_column(found: files.Document) -> None:
    table = _table(found, "prices")
    table["columns"].append("volume")
    for row in table["rows"]:
        row.append("1")


def _without_table(found: files.Document) -> None:
    del found["tables"]["fx_rates"]


def _runs(column: str, value: str) -> Any:
    return _set("import_runs", 2, column, value)


BIG = "9" * 101

SPOILT: Sequence[tuple[str, Any, str]] = [
    ("unknown column", _with_column, "prices"),
    ("missing column", _without_column, "prices"),
    ("missing table", _without_table, "fx_rates"),
    ("number for text", _set("transactions", 2, "units", 5), "transactions, row 2"),
    ("text for number", _set("instruments", 1, "id", "3"), "instruments, row 1"),
    ("huge number", _set("instruments", 1, "id", 2**70), "instruments, row 1"),
    (
        "half a character",
        _set("instruments", 2, "name", "\ud800"),
        "instruments, row 2",
    ),
    ("no id", _set("instruments", 1, "id", None), "instruments, row 1"),
    ("no date of history", _set("snapshots", 1, "date", None), "snapshots, row 1"),
    ("no name", _set("instruments", 1, "name", None), "instruments, row 1"),
    ("no such instrument", _set("prices", 1, "instrument_id", 77), "prices, row 1"),
    (
        "no such transaction",
        _set("cash_entries", 1, "transaction_id", 77),
        "cash_entries, row 1",
    ),
    ("no such run", _set("import_sheet_figures", 2, "run_id", 77), "row 2"),
    ("no such market", _set("instruments", 1, "market_code", "XXX"), "row 1"),
    ("the same id twice", _again("transactions"), "transactions, row 6"),
    ("the same day twice", _again("snapshots"), "snapshots, row 3"),
    ("a type of no kind", _set("transactions", 1, "type", "Gift"), "row 1"),
    ("no month 13", _set("transactions", 2, "date", "2024-13-45"), "row 2"),
    ("a date run together", _set("cash_entries", 1, "date", "20240102"), "row 1"),
    ("not a figure", _set("transactions", 1, "units", "ten"), "row 1"),
    ("not a number", _set("transactions", 1, "price", "NaN"), "row 1"),
    ("no end", _set("cash_entries", 1, "amount", "Infinity"), "row 1"),
    ("beyond belief", _set("transactions", 1, "units", "1E+999999"), "row 1"),
    ("too fine", _set("fx_rates", 1, "rate", "1E-999999"), "fx_rates, row 1"),
    ("too long", _set("snapshots", 2, "cost", BIG), "snapshots, row 2"),
    (
        "a figure of the sheet's",
        _set("import_sheet_figures", 1, "units", "x"),
        "import_sheet_figures, row 1",
    ),
    ("more sold than held", _set("transactions", 5, "units", "1"), "row 5"),
    ("a split of nothing", _set("transactions", 2, "split_ratio", "0"), "row 2"),
    ("counts that are a list", _runs("counts", "[]"), "import_runs, row 2"),
    ("counts that are not JSON", _runs("counts", "{"), "import_runs, row 2"),
    ("changes of another shape", _runs("adjustments", '[{"a": 1}]'), "row 2"),
    ("formulas too deep", _runs("formulas", "[" * 100_000), "row 2"),
    ("a time that is none", _runs("imported_at", "today"), "row 2"),
]


@pytest.mark.parametrize(
    ("spoil", "place"),
    [(spoil, place) for _, spoil, place in SPOILT],
    ids=[name for name, _, _ in SPOILT],
)
def test_a_spoilt_export_is_refused_and_nothing_changes(
    export: Export, target: sqlite3.Connection, spoil: Any, place: str
) -> None:
    restore(target, export)
    before = contents(target)
    with pytest.raises(Refused) as caught:
        restore(target, files.changed(export, spoil))
    said = str(caught.value)
    assert said.startswith("The export is damaged or was changed: ")
    assert said.endswith("Nothing was changed.")
    assert place in said
    assert contents(target) == before


def test_a_table_its_level_did_not_have_is_refused(export: Export) -> None:
    found = read(export)
    extra = found.tables | {"later": dump.TableDump([], [])}
    with pytest.raises(Refused, match="its version did not have"):
        service.prepare(replace(found, tables=extra))


# --- putting it in place -----------------------------------------------------


@pytest.mark.parametrize("table", ["instruments", "fx_rates", "import_sheet_figures"])
def test_a_failure_part_way_leaves_everything_as_it_was(
    export: Export,
    target: sqlite3.Connection,
    monkeypatch: pytest.MonkeyPatch,
    table: str,
) -> None:
    restore(target, export)
    target.execute("UPDATE instruments SET name = 'As it was' WHERE id = 5")
    target.commit()
    before = contents(target)
    insert = service._insert

    def fail(
        conn: sqlite3.Connection, name: str, columns: Sequence[str], row: Any
    ) -> None:
        if name == table:
            raise sqlite3.OperationalError("disk is full")
        insert(conn, name, columns, row)

    with closing(service.prepare(read(export))) as prepared:
        monkeypatch.setattr(service, "_insert", fail)
        with pytest.raises(sqlite3.OperationalError):
            service.restore(target, prepared)
    assert not target.in_transaction
    assert contents(target) == before


def test_rows_that_come_out_different_are_not_kept(
    export: Export, target: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    restore(target, export)
    before = contents(target)
    insert = service._insert

    def alter(
        conn: sqlite3.Connection, name: str, columns: Sequence[str], row: Any
    ) -> None:
        if name == "fx_rates":
            row = [*row]
            row[list(columns).index("rate")] = "2"
        insert(conn, name, columns, row)

    with closing(service.prepare(read(export))) as prepared:
        monkeypatch.setattr(service, "_insert", alter)
        with pytest.raises(service.Mismatch):
            service.restore(target, prepared)
    assert contents(target) == before


def test_without_commit_the_transaction_is_the_callers(
    export: Export, target: sqlite3.Connection
) -> None:
    with closing(service.prepare(read(export))) as prepared:
        target.execute("BEGIN IMMEDIATE")
        service.restore(target, prepared, commit=False)
    assert target.in_transaction
    target.rollback()
    assert not contents(target)["instruments"].rows


def test_every_amount_and_date_column_is_checked(
    target: sqlite3.Connection,
) -> None:
    checked = service.DATE_COLUMNS | service.AMOUNT_COLUMNS
    for table in dump.RESTORE_TABLES:
        for column in dump.columns(target, table):
            name = column["name"]
            if name in ("date", "amount", "price", "rate", "units", "cost", "value"):
                assert (table, name) in checked
    assert ("import_sheet_figures", "dividends") in checked
    assert ("snapshots", "expected_annual_dividends") in checked
    assert ("instruments", "expired_on") in checked


def test_the_scratch_database_is_in_memory(
    export: Export, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    before = sorted(tmp_path.iterdir())
    with closing(service.prepare(read(export))) as prepared:
        assert prepared.execute("PRAGMA database_list").fetchone()["file"] == ""
    assert sorted(tmp_path.iterdir()) == before


def test_the_refusal_of_an_oversell_says_what_is_wrong(export: Export) -> None:
    data = files.changed(export, _set("transactions", 5, "units", "1"))
    with pytest.raises(Refused, match="Cannot sell 1 units"):
        service.prepare(read(data))


def test_a_database_of_another_shape_is_not_written(export: Export) -> None:
    with closing(sqlite3.connect(":memory:")) as other:
        other.row_factory = sqlite3.Row
        migrate(other)
        other.execute("ALTER TABLE prices ADD COLUMN volume TEXT")
        with (
            closing(service.prepare(read(export))) as prepared,
            pytest.raises(service.Mismatch),
        ):
            service.restore(other, prepared)
        assert not dump.tables(other)["instruments"].rows


def test_reader_limits_are_generous_for_the_demo(config: Config) -> None:
    create_app(replace(config, demo=True))
    export = files.export_of(config.data_dir / DB_FILENAME)
    assert len(export) < reader.MAX_BYTES // 20
    assert json.loads(files.members(export)["restore.json"])["tables"]
