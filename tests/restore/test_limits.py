"""What opening and checking an upload may cost. All figures invented."""

import time
import tracemalloc
from pathlib import Path

import pytest
from tests.restore import files, filled

from importer.cells import CellError, parse_number
from restore import reader, service
from restore.reader import Refused

MIB = 1024 * 1024


@pytest.fixture(scope="module")
def export(tmp_path_factory: pytest.TempPathFactory) -> bytes:
    path = tmp_path_factory.mktemp("limits") / "portfolio.db"
    filled.make(path)
    return files.export_of(path)


def with_units(export: bytes, value: str) -> bytes:
    return files.changed(
        export, lambda found: files.cell(found, "transactions", 1, "units", value)
    )


def refused_cheaply(data: bytes, ceiling: int) -> str:
    tracemalloc.start()
    started = time.monotonic()
    try:
        with pytest.raises(Refused) as caught:
            service.prepare(reader.read(data))
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert time.monotonic() - started < 10
    assert peak < ceiling, f"{peak / MIB:.0f} MiB"
    return str(caught.value)


def test_an_enormous_figure_is_refused_before_it_is_taken_apart(
    export: bytes,
) -> None:
    data = with_units(export, "1." + "0" * 20_000_000)
    assert len(data) < 100_000
    said = refused_cheaply(data, 150 * MIB)
    assert "units is not a number the app can hold" in said


def test_a_value_past_the_limit_of_any_is_refused_by_the_reader(
    export: bytes,
) -> None:
    long = "x" * (reader.MAX_VALUE + 1)
    data = files.changed(
        export,
        lambda found: files.cell(found, "transactions", 1, "remarks", long),
    )
    said = refused_cheaply(data, 220 * MIB)
    assert "transactions, row 1" in said


def test_the_longest_a_form_can_send_is_restored(export: bytes) -> None:
    # A form's request is at most 1 MiB.
    value = "1." + "0" * (MIB - 2)
    service.prepare(reader.read(with_units(export, value))).close()


def test_the_importer_takes_no_longer_a_figure_than_a_cell_can_hold() -> None:
    assert parse_number("1." + "0" * 32_000) == 1
    with pytest.raises(CellError):
        parse_number("1." + "0" * 40_000)


def test_a_bulky_member_that_is_not_read_is_refused(export: bytes) -> None:
    members = files.members(export)
    members["notes.txt"] = b"0" * (reader.MAX_UNPACKED + 1)
    refused_cheaply(files.zipped(members), 50 * MIB)


def test_the_kept_export_is_still_within_the_limits() -> None:
    path = Path(__file__).parent / "version1-restore.json"
    read = reader.read(files.holding(path.read_bytes()))
    assert read.unsure_day is None
    service.prepare(read).close()
