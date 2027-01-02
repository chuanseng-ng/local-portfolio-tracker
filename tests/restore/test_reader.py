"""Reading an uploaded export, which is not to be trusted."""

import io
import json
import zipfile
from pathlib import Path
from typing import Any

import pytest
from tests.restore import files, filled

from restore import reader
from restore.reader import Refused, read


@pytest.fixture(scope="module")
def export(tmp_path_factory: pytest.TempPathFactory) -> bytes:
    path: Path = tmp_path_factory.mktemp("reader") / "portfolio.db"
    filled.make(path)
    return files.export_of(path)


def refusal(data: bytes) -> str:
    with pytest.raises(Refused) as caught:
        read(data)
    return str(caught.value)


def test_an_export_is_read(export: bytes) -> None:
    found = read(export)
    assert found.exported_at == filled.NOW
    assert found.migrations[0] == "0001_initial.sql"
    assert list(found.tables)[0] == "markets"  # before what refers to them
    assert len(found.tables["cash_entries"].rows) == 1 + len(filled.AWKWARD_TEXTS)


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"date,cost\n",
        b"PK\x03\x04 and then nothing of a zip",
        files.zipped({"xl/workbook.xml": b"<workbook/>"}),
        files.zipped({"data/restore.json": b"{}"}),
    ],
    ids=["empty", "csv", "broken zip", "workbook", "in a folder"],
)
def test_what_is_no_export_is_refused(data: bytes) -> None:
    assert refusal(data) == reader.NOT_EXPORT


def test_an_export_from_before_says_so(export: bytes) -> None:
    old = files.members(export)
    del old["restore.json"]
    assert refusal(files.zipped(old)) == reader.TOO_OLD


def test_a_file_over_10_mb_is_refused() -> None:
    assert refusal(b"x" * (reader.MAX_BYTES + 1)) == reader.TOO_LARGE


def test_restore_json_twice_is_refused(export: bytes) -> None:
    out = io.BytesIO(export)
    with (
        zipfile.ZipFile(out, "a") as archive,
        pytest.warns(UserWarning, match="Duplicate name"),
    ):
        archive.writestr("restore.json", files.members(export)["restore.json"])
    assert refusal(out.getvalue()) == reader.DAMAGED


def test_too_many_files_are_refused(export: bytes) -> None:
    many = files.members(export) | {f"{n}.csv": b"" for n in range(reader.MAX_MEMBERS)}
    assert refusal(files.zipped(many)) == reader.UNSAFE


@pytest.mark.parametrize(
    "name",
    [
        "../restore.json.bak",
        "a/../../b.csv",
        "/etc/passwd",
        "C:/x.csv",
        "..\\x.csv",
        "inner.zip",
        "Inner.ZIP",
        "backup.tar.gz",
        "old.7z",
    ],
)
def test_outside_paths_and_archives_within_are_refused(
    export: bytes, name: str
) -> None:
    data = files.zipped(files.members(export) | {name: b"x"})
    assert refusal(data) == reader.UNSAFE


def test_an_encrypted_member_is_refused(export: bytes) -> None:
    data = bytearray(files.holding(files.members(export)["restore.json"]))
    # The flag that says "encrypted", in the directory's entry.
    data[data.index(b"PK\x01\x02") + 8] |= 1
    assert refusal(bytes(data)) == reader.UNSAFE


@pytest.mark.parametrize("compression", [zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA])
def test_only_deflate_is_unpacked(export: bytes, compression: int) -> None:
    # The others cannot be unpacked a little at a time.
    data = files.zipped(files.members(export), compression)
    assert refusal(data) == reader.UNSAFE


def test_a_zip_bomb_is_refused_by_its_size(monkeypatch: pytest.MonkeyPatch) -> None:
    bomb = files.holding(b" " * (reader.MAX_JSON + 1))
    assert len(bomb) < 1024 * 1024

    def unread(*_args: object) -> None:
        pytest.fail("it was unpacked")

    monkeypatch.setattr(zipfile.ZipFile, "open", unread)
    assert refusal(bomb) == reader.UNSAFE


def test_all_the_members_together_are_limited(
    export: bytes, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(reader, "MAX_UNPACKED", 1000)
    assert refusal(export) == reader.UNSAFE


def test_a_size_the_zip_lies_about_is_not_believed(export: bytes) -> None:
    data = bytearray(files.holding(files.members(export)["restore.json"]))
    entry = data.index(b"PK\x01\x02")
    data[entry + 24 : entry + 28] = (10).to_bytes(4, "little")
    assert refusal(bytes(data)) in (reader.DAMAGED, reader.NOT_EXPORT)


def test_a_damaged_member_is_refused(export: bytes) -> None:
    data = bytearray(files.holding(files.members(export)["restore.json"]))
    data[60] ^= 0xFF
    assert refusal(bytes(data)) == reader.DAMAGED


def test_no_other_member_is_opened(
    export: bytes, monkeypatch: pytest.MonkeyPatch
) -> None:
    opened: list[str] = []
    real = zipfile.ZipFile.open

    def noted(self: zipfile.ZipFile, name: Any, *args: Any) -> Any:
        opened.append(getattr(name, "filename", str(name)))
        return real(self, name, *args)

    monkeypatch.setattr(zipfile.ZipFile, "open", noted)
    read(export)
    assert opened == ["restore.json"]


@pytest.mark.parametrize(
    "text",
    [
        b"",
        b"{",
        b"[]",
        b"null",
        b'"local-portfolio-tracker"',
        b"[" * 100_000,
        b'{"format": NaN}',
        b"\xff\xfe\x00",
        b'{"format_version": ' + b"9" * 10_000 + b"}",
    ],
    ids=["empty", "cut", "list", "null", "text", "deep", "nan", "bytes", "digits"],
)
def test_what_is_not_the_json_of_an_export_is_refused(text: bytes) -> None:
    assert refusal(files.holding(text)) == reader.DAMAGED


def test_too_many_values_are_refused(
    export: bytes, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(reader, "MAX_ITEMS", 100)
    assert refusal(export) == reader.DAMAGED


def test_a_key_given_twice_is_refused(export: bytes) -> None:
    text = files.members(export)["restore.json"]
    twice = text.replace(b'{"format":', b'{"format":"x","format":', 1)
    assert refusal(files.holding(twice)) == reader.DAMAGED


def _another_format(found: files.Document) -> None:
    found["format"] = "something-else"


def test_another_apps_file_is_refused(export: bytes) -> None:
    assert refusal(files.changed(export, _another_format)) == reader.NOT_EXPORT


@pytest.mark.parametrize("version", [2, 99])
def test_a_newer_format_says_to_update(export: bytes, version: int) -> None:
    def newer(found: files.Document) -> None:
        found["format_version"] = version
        found["something_new"] = {}

    assert refusal(files.changed(export, newer)) == reader.NEWER


def test_a_newer_database_says_to_update(export: bytes) -> None:
    def newer(found: files.Document) -> None:
        found["migrations"].append("9999_from_the_future.sql")

    assert refusal(files.changed(export, newer)) == reader.NEWER


@pytest.mark.parametrize("migrations", [[], ["0001_initial.sql"]])
def test_a_database_from_before_restoring_is_refused(
    export: bytes, migrations: list[str]
) -> None:
    def older(found: files.Document) -> None:
        found["migrations"] = migrations

    assert refusal(files.changed(export, older)) == reader.TOO_OLD


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("format_version", "1"),
        ("format_version", 0),
        ("format_version", True),
        ("format_version", 1.0),
        ("migrations", "0001_initial.sql"),
        ("migrations", [1]),
        ("exported_at", 5),
        ("exported_at", "yesterday"),
        ("exported_at", "2027-01-02"),
        ("tables", []),
        ("tables", {"instruments": []}),
        ("tables", {"instruments": {"columns": ["id"]}}),
        ("tables", {"instruments": {"columns": [1], "rows": []}}),
        ("tables", {"instruments": {"columns": ["id", "id"], "rows": []}}),
        ("tables", {"instruments": {"columns": ["id"], "rows": {}}}),
        ("extra", 1),
    ],
)
def test_another_shape_is_refused(export: bytes, key: str, value: object) -> None:
    def misshapen(found: files.Document) -> None:
        found[key] = value

    said = refusal(files.changed(export, misshapen))
    table = "instruments" if value not in ([], 1.0) and key == "tables" else None
    assert said == reader.damaged(table)


def test_a_repeated_migration_is_refused(export: bytes) -> None:
    def repeated(found: files.Document) -> None:
        found["migrations"].append(found["migrations"][0])

    assert refusal(files.changed(export, repeated)) == reader.DAMAGED


@pytest.mark.parametrize("value", [1.5, True, [], {}])
def test_a_value_is_text_a_whole_number_or_nothing(
    export: bytes, value: object
) -> None:
    def wrong(found: files.Document) -> None:
        files.cell(found, "transactions", 2, "units", value)

    said = refusal(files.changed(export, wrong))
    # A figure that is no whole number is refused before there are rows.
    place = () if isinstance(value, float) else ("transactions", 2)
    assert said == reader.damaged(*place)


@pytest.mark.parametrize("row", [[], "row", None])
def test_a_row_of_another_length_is_refused(export: bytes, row: object) -> None:
    def wrong(found: files.Document) -> None:
        found["tables"]["prices"]["rows"][1] = row

    said = refusal(files.changed(export, wrong))
    assert said == reader.damaged("prices", 2)


def test_the_name_of_a_strange_table_is_not_echoed(export: bytes) -> None:
    def strange(found: files.Document) -> None:
        found["tables"]["<script>"] = {"columns": [], "rows": "no"}

    assert "<script>" not in refusal(files.changed(export, strange))


def test_the_messages_say_nothing_was_changed() -> None:
    assert reader.damaged() == (
        "The export is damaged or was changed. Nothing was changed."
    )
    assert reader.damaged("transactions", 1200, "units is not a number") == (
        "The export is damaged or was changed: transactions, row 1,200 "
        "(units is not a number). Nothing was changed."
    )
    assert json.dumps(reader.damaged("prices")).endswith(
        'prices. Nothing was changed."'
    )
