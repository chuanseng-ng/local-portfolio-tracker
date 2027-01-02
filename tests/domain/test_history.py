"""The history page's figures, worked by hand. All invented."""

from datetime import date, timedelta
from decimal import Decimal

import pytest

from domain.history import (
    Day,
    chart,
    dividends,
    gain,
    gain_ratio,
    range_of,
    sample,
    start_of,
    ticks,
    window,
)
from setup.money import fmt_axis

D = Decimal


def day(when: str, value: str = "100", cost: str = "100", collected: str = "0") -> Day:
    return Day(date.fromisoformat(when), D(cost), D(value), D(collected))


@pytest.mark.parametrize(
    ("text", "key"),
    [("1m", "1m"), ("6m", "6m"), ("all", "all"), ("", "1y"), ("2w", "1y")],
)
def test_an_unknown_range_is_a_year(text: str, key: str) -> None:
    assert range_of(text) == key


@pytest.mark.parametrize(
    ("key", "end", "start"),
    [
        ("1m", "2027-03-31", "2027-02-28"),
        ("6m", "2027-01-02", "2026-07-02"),
        ("1y", "2028-02-29", "2027-02-28"),
        ("1y", "2027-01-02", "2026-01-02"),
    ],
)
def test_a_range_starts_the_same_day_months_before(
    key: str, end: str, start: str
) -> None:
    assert start_of(key, date.fromisoformat(end)) == date.fromisoformat(start)


def test_all_has_no_start() -> None:
    assert start_of("all", date(2027, 1, 2)) is None


def test_the_window_ends_at_the_latest_row() -> None:
    rows = [day("2025-05-01"), day("2025-05-31"), day("2025-06-01"), day("2025-07-01")]
    found = window(rows, "1m")
    assert [r.date for r in found.rows] == [date(2025, 6, 1), date(2025, 7, 1)]
    assert found.baseline == rows[1]
    assert found.start == date(2025, 6, 1)
    assert window(rows, "all").rows == rows
    assert window(rows, "all").baseline is None
    assert window([], "1y").rows == []


def test_gain_is_the_difference_of_what_is_shown() -> None:
    # 100.005 is shown as 100.01 and 90.004 as 90.00.
    row = day("2026-01-01", value="100.005", cost="90.004")
    assert gain(row) == D("10.01")
    assert gain_ratio(day("2026-01-01", value="90", cost="120")) == D("-0.25")
    assert gain_ratio(day("2026-01-01", value="5", cost="0")) is None


def test_a_short_series_is_not_sampled() -> None:
    rows = [day("2026-01-01"), day("2026-01-02")]
    assert sample(rows) == rows


def test_a_long_series_keeps_its_ends_and_its_dip() -> None:
    first = date(2021, 1, 1)
    rows = [
        Day(first + timedelta(days=n), D(100), D(1000 + n), D(0)) for n in range(2000)
    ]
    rows[700] = Day(rows[700].date, D(100), D(5), D(0))
    rows[1300] = Day(rows[1300].date, D(100), D(9999), D(0))
    found = sample(rows)
    assert len(found) <= 240
    assert found[0] == rows[0]
    assert found[-1] == rows[-1]
    assert rows[700] in found
    assert rows[1300] in found
    assert [r.date for r in found] == sorted({r.date for r in found})


def test_dividends_are_the_change_in_the_running_total() -> None:
    rows = [
        day("2025-12-31", collected="100"),
        day("2026-01-15", collected="130.50"),
        day("2026-01-31", collected="130.50"),
        day("2026-02-10", collected="120"),
        # No row in March: April takes what came since February.
        day("2026-04-01", collected="160"),
    ]
    found = dividends(rows[1:], rows[0], "1y")
    assert [(p.label, p.amount) for p in found] == [
        ("Apr 2026", D("40")),
        ("Feb 2026", D("-10.50")),
        ("Jan 2026", D("30.50")),
    ]
    assert [p.bar for p in found] == ["100.00%", "26.25%", "76.25%"]


def test_without_an_earlier_row_the_first_is_the_starting_point() -> None:
    rows = [day("2026-01-15", collected="500"), day("2026-01-16", collected="525")]
    assert [p.amount for p in dividends(rows, None, "1y")] == [D("25")]
    assert dividends(rows[:1], None, "1y") == []


def test_a_month_is_split_into_weeks() -> None:
    rows = [
        day("2026-12-27", collected="1"),  # a Sunday
        day("2026-12-28", collected="3"),  # a Monday
        day("2027-01-02", collected="6"),
    ]
    assert [(p.label, p.amount) for p in dividends(rows[1:], rows[0], "1m")] == [
        ("Week of 28 Dec 2026", D("5"))
    ]


def test_all_goes_by_year_beyond_two_years() -> None:
    rows = [
        day("2023-06-01", collected="10"),
        day("2024-06-01", collected="25"),
        day("2026-06-01", collected="45"),
    ]
    assert [(p.label, p.amount) for p in dividends(rows, None, "all")] == [
        ("2026", D("20")),
        ("2024", D("15")),
    ]
    assert [p.label for p in dividends(rows[:2], None, "all")] == ["Jun 2024"]


def test_ticks_are_round_and_cover_both_ends() -> None:
    assert ticks(D(90), D(110)) == [D(90), D(95), D(100), D(105), D(110)]
    # A fifth of 47,000 is 9,400: the next round step is 10,000.
    assert ticks(D("101000"), D("148000")) == [
        D(100000),
        D(110000),
        D(120000),
        D(130000),
        D(140000),
        D(150000),
    ]
    level = ticks(D(100), D(100))
    assert level[0] <= 100 < level[-1]
    empty = ticks(D(0), D(0))
    assert empty[0] <= 0 < empty[-1]


def test_the_chart_places_days_by_date_and_parts_gain_from_loss() -> None:
    drawn = chart(
        [day("2026-01-01", value="90"), day("2026-01-05", value="110")],
    )
    assert drawn is not None
    assert drawn.value_points == "0.0,300.0 1000.0,0.0"
    assert drawn.cost_points == "0.0,150.0 1000.0,150.0"
    assert drawn.loss_areas == ["0.0,300.0 500.0,150.0 0.0,150.0"]
    assert drawn.gain_areas == ["500.0,150.0 1000.0,0.0 1000.0,150.0"]
    assert drawn.labels == [D(110), D(105), D(100), D(95), D(90)]
    assert (drawn.first, drawn.middle, drawn.last) == (
        date(2026, 1, 1),
        date(2026, 1, 3),
        date(2026, 1, 5),
    )


def test_a_gap_takes_its_width() -> None:
    drawn = chart([day("2026-01-01"), day("2026-01-02"), day("2026-01-11")])
    assert drawn is not None
    assert [p.split(",")[0] for p in drawn.value_points.split()] == [
        "0.0",
        "100.0",
        "1000.0",
    ]


def test_one_row_is_not_a_chart() -> None:
    assert chart([day("2026-01-01")]) is None


@pytest.mark.parametrize(
    ("amount", "shown"),
    [
        ("0", "S$ 0"),
        ("500", "S$ 500"),
        ("2500", "S$ 2.5k"),
        ("150000", "S$ 150k"),
        ("1250000", "S$ 1.25m"),
        ("1000025", "S$ 1.000025m"),
        ("-2000", "−S$ 2k"),
    ],
)
def test_the_axis_is_written_short_but_exactly(amount: str, shown: str) -> None:
    assert fmt_axis(D(amount), "S$") == shown
