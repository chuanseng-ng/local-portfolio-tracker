"""Small files that would cost a great deal to read. All made here."""

import itertools
from collections.abc import Callable
from typing import Any

import pytest
from tests.importer.workbook import Sheets, build, day, happy, rezip, with_member

from importer import archive
from importer.parser import parse_workbook

TODAY = day(2024, 7, 15).date()
MB = 1024 * 1024
SLOW = "This file took too long to read."


def message(data: bytes, **kwargs: Any) -> str:
    book, problems = parse_workbook(data, TODAY, **kwargs)
    assert book is None
    (problem,) = problems
    assert (problem.sheet, problem.row) == ("", None)
    return problem.message


def edited(name: str, change: Callable[[bytes], bytes], data: bytes = b"") -> bytes:
    return rezip(data or build(), {name: lambda _name, content: change(content)})


def padded(size: int) -> Callable[[bytes], bytes]:
    """The part grown to a size with spaces, which zip packs to nearly nothing."""

    def grow(content: bytes) -> bytes:
        end = content.rindex(b"</")
        return content[:end] + b" " * (size - len(content)) + content[end:]

    return grow


def never(*_args: object, **_kwargs: object) -> None:
    pytest.fail("openpyxl was given the file")


@pytest.mark.parametrize(
    ("part", "megabytes"),
    [
        ("xl/styles.xml", 2),
        ("xl/worksheets/sheet1.xml", 40),
        ("xl/sharedStrings.xml", 30),
        ("xl/theme/theme1.xml", 10),
        ("docProps/core.xml", 10),
    ],
)
def test_a_part_that_unpacks_to_too_much(
    part: str, megabytes: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    if part == "xl/sharedStrings.xml":  # openpyxl writes its text inline
        data = with_member(build(), part, b" " * (megabytes * MB + 1))
    else:
        data = edited(part, padded(megabytes * MB + 1))
    assert len(data) < 300 * 1024
    monkeypatch.setattr(archive, "_reader", never)
    assert message(data) == (
        f"The workbook has a part ({part}) that unpacks to more than {megabytes} MB."
    )


def test_a_part_at_its_limit_is_read() -> None:
    data = edited("xl/styles.xml", padded(2 * MB))
    assert parse_workbook(data, TODAY)[0] is not None


@pytest.mark.parametrize("part", ["xl/worksheets/sheet1.xml", "xl/workbook.xml"])
def test_a_part_of_millions_of_elements(
    part: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Within the size limits, and gigabytes of memory once it is a tree.
    def crowd(content: bytes) -> bytes:
        end = content.rindex(b"</")
        return content[:end] + b"<c/>" * 2_000_001 + content[end:]

    data = edited(part, crowd)
    assert len(data) < 100 * 1024
    monkeypatch.setattr(archive, "_reader", never)
    assert message(data) == (
        f"The workbook has a part ({part}) with too much in it to read."
    )


def test_sheets_sharing_one_part(monkeypatch: pytest.MonkeyPatch) -> None:
    data = edited(
        "xl/_rels/workbook.xml.rels",
        lambda content: content.replace(b"sheet2.xml", b"sheet1.xml"),
    )
    monkeypatch.setattr(archive, "_reader", never)
    assert message(data) == "The workbook has two sheets that share one part."


def test_one_relationship_listed_as_many_sheets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    data = edited(
        "xl/workbook.xml",
        lambda content: content.replace(b'r:id="rId2"', b'r:id="rId1"'),
    )
    monkeypatch.setattr(archive, "_reader", never)
    assert message(data) == "The workbook has two sheets that share one part."


def test_each_reference_to_a_sheet_counts_towards_the_whole(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 27 sheets on one 8 MB part: 216 MB to read.
    def repeat(content: bytes) -> bytes:
        start = content.index(b"<sheet ")
        one = content[start : content.index(b"/>", start) + 2]
        return content.replace(one, one * 27)

    data = edited("xl/workbook.xml", repeat)
    data = edited("xl/worksheets/sheet1.xml", padded(8 * MB), data)
    assert len(data) < 100 * 1024
    monkeypatch.setattr(archive, "_reader", never)
    assert message(data) == "The workbook unpacks to more than 100 MB."


def test_a_sheet_whose_part_is_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    data = edited(
        "xl/_rels/workbook.xml.rels",
        lambda content: content.replace(b"sheet2.xml", b"sheet99.xml"),
    )
    monkeypatch.setattr(archive, "_reader", never)
    assert message(data) == "The workbook has a sheet whose part is missing."


def test_a_workbook_kept_somewhere_else_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # openpyxl would follow this; the checks above would not have.
    data = edited(
        "[Content_Types].xml",
        lambda content: content.replace(b"/xl/workbook.xml", b"/xl/other.xml"),
    )
    monkeypatch.setattr(archive, "_reader", never)
    assert message(data) == "This file is not an .xlsx workbook."


def test_entities_in_the_relationships_are_not_expanded() -> None:
    attack = (
        b'<?xml version="1.0"?><!DOCTYPE r [<!ENTITY a "aaaaaaaaaa">]>'
        b"<Relationships>&a;</Relationships>"
    )
    data = edited("xl/_rels/workbook.xml.rels", lambda _content: attack)
    assert message(data) == archive.UNREADABLE


# --- the time it may take ---------------------------------------------------


def clock(step: float) -> Callable[[], float]:
    """A clock that moves by ``step`` seconds each time it is read."""
    ticks = itertools.count()
    return lambda: next(ticks) * step


def long_sheet() -> Sheets:
    sheets = happy()
    sheets["Spare"] = [["x"]] * 500
    return sheets


@pytest.mark.parametrize("step", [31.0, 0.1])
def test_a_file_that_takes_too_long(step: float) -> None:
    assert message(build(long_sheet()), clock=clock(step)) == SLOW


def test_the_time_is_for_the_whole_parse() -> None:
    # Enough to read the sheets, not to work through their rows as well.
    data = build()
    reads = 0

    def counting() -> float:
        nonlocal reads
        reads += 1
        return 0.0

    assert parse_workbook(data, TODAY, clock=counting)[0] is not None
    total = reads

    seen = itertools.count(1)
    assert message(data, clock=lambda: 0.0 if next(seen) < total else 31.0) == SLOW


def test_a_quick_file_is_read_under_a_moving_clock() -> None:
    assert parse_workbook(build(), TODAY, clock=clock(0.001))[0] is not None
