"""The history page's figures, worked by hand. All invented."""

from datetime import date, timedelta
from decimal import Decimal

import pytest

from domain.conversion import RateBook
from domain.history import (
    SAMPLE_LIMIT,
    Day,
    Dividend,
    Income,
    chart,
    gain,
    gain_ratio,
    glance,
    income,
    range_of,
    sample,
    start_of,
    ticks,
    window,
)
from setup.money import fmt_axis

D = Decimal


def day(when: str, value: str = "100", cost: str = "100") -> Day:
    return Day(date.fromisoformat(when), D(cost), D(value))


def paid(when: str, amount: str, currency: str = "SGD") -> Dividend:
    return Dividend(date.fromisoformat(when), currency, D(amount))


def counted(
    payments: list[Dividend],
    key: str = "1y",
    start: str | None = "2026-01-02",
    first: str = "2026-01-02",
    last: str = "2027-01-02",
    rates: dict[str, Decimal] | None = None,
    today: str | None = None,
) -> Income:
    # Each currency at one rate, on file for every week.
    weeks = [date(2020, 1, 6) + timedelta(weeks=n) for n in range(400)]
    book = RateBook(
        {c: [(week, rate) for week in weeks] for c, rate in (rates or {}).items()}
    )
    return income(
        payments,
        book,
        key,
        None if start is None else date.fromisoformat(start),
        date.fromisoformat(first),
        date.fromisoformat(last),
        date.fromisoformat(today or last),
    )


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
    assert found.start == date(2025, 6, 1)
    assert window(rows, "all").rows == rows
    assert window([], "1y").rows == []


def test_gain_is_the_difference_of_what_is_shown() -> None:
    # 100.005 is shown as 100.01 and 90.004 as 90.00.
    row = day("2026-01-01", value="100.005", cost="90.004")
    assert gain(row) == D("10.01")
    assert gain_ratio(day("2026-01-01", value="90", cost="120")) == D("-0.25")


@pytest.mark.parametrize(
    ("value", "cost"), [("5", "0"), ("250", "-200"), ("-100", "-200")]
)
def test_there_is_no_percentage_on_a_cost_of_nothing_or_less(
    value: str, cost: str
) -> None:
    assert gain_ratio(day("2026-01-01", value=value, cost=cost)) is None


def test_a_short_series_is_not_sampled() -> None:
    rows = [day("2026-01-01"), day("2026-01-02")]
    assert sample(rows) == rows


def test_up_to_800_rows_are_all_kept() -> None:
    first = date(2021, 1, 1)
    rows = [Day(first + timedelta(days=n), D(900), D(n % 7)) for n in range(801)]
    assert sample(rows[:800]) == rows[:800]
    assert len(sample(rows)) <= SAMPLE_LIMIT == 800 < len(rows)


def long_series(value: str = "1000", cost: str = "900") -> list[Day]:
    first = date(2021, 1, 1)
    return [Day(first + timedelta(days=n), D(cost), D(value)) for n in range(2000)]


def test_a_long_series_keeps_its_ends_and_its_dip() -> None:
    first = date(2021, 1, 1)
    rows = [Day(first + timedelta(days=n), D(100), D(1000 + n)) for n in range(2000)]
    rows[700] = Day(rows[700].date, D(100), D(5))
    rows[1300] = Day(rows[1300].date, D(100), D(9999))
    found = sample(rows)
    assert len(found) <= SAMPLE_LIMIT
    assert found[0] == rows[0]
    assert found[-1] == rows[-1]
    assert rows[700] in found
    assert rows[1300] in found
    assert [r.date for r in found] == sorted({r.date for r in found})


def test_a_long_series_keeps_a_cost_spike_and_the_loss_it_makes() -> None:
    rows = long_series()
    rows[700] = Day(rows[700].date, D(5000), D(1000))
    found = sample(rows)
    assert len(found) <= SAMPLE_LIMIT
    assert rows[700] in found
    drawn = chart(found)
    assert drawn is not None
    assert drawn.loss_areas
    assert drawn.labels[0] >= 5000


def test_a_long_series_keeps_the_extremes_of_cost_and_of_gain() -> None:
    rows = long_series()
    # Within one span: the value's ends, the cost's ends and the gain's, each on
    # a day of its own.
    figures = [
        ("900", "1500"),  # highest value
        ("850", "500"),  # lowest value
        ("1300", "1200"),  # highest cost
        ("600", "800"),  # lowest cost
        ("1200", "700"),  # lowest gain
        ("700", "1400"),  # highest gain
    ]
    for offset, (cost, value) in enumerate(figures):
        rows[1000 + offset] = Day(rows[1000 + offset].date, D(cost), D(value))
    found = sample(rows)
    assert all(row in found for row in rows[1000:1006])
    assert [r.date for r in found] == sorted({r.date for r in found})


def test_dividends_are_those_dated_in_each_month() -> None:
    found = counted(
        [
            paid("2026-01-15", "30.50"),
            paid("2026-02-10", "5"),
            paid("2026-02-28", "5"),
            paid("2026-04-01", "40"),
        ]
    )
    assert [(p.label, p.amount) for p in found.periods] == [
        ("Apr 2026", D("40")),
        ("Feb 2026", D("10")),
        ("Jan 2026", D("30.50")),
    ]
    assert [p.bar for p in found.periods] == ["100.00%", "25.00%", "76.25%"]
    assert found.total == D("80.50")
    assert found.left_out == []
    assert not found.foreign


def test_dividends_are_counted_from_the_start_to_the_last_day() -> None:
    found = counted(
        [
            paid("2026-01-01", "1"),  # before the range
            paid("2026-01-02", "2"),
            paid("2027-01-02", "4"),
            paid("2027-01-03", "8"),  # after the latest row
        ],
        first="2026-03-01",
    )
    assert found.total == D(6)
    assert found.later == 1


@pytest.mark.parametrize("key", ["1m", "6m", "1y", "all"])
def test_dividends_after_the_latest_row_count_up_to_today(key: str) -> None:
    latest = date(2027, 1, 2)
    start = start_of(key, latest)
    found = counted(
        [
            paid("2027-01-02", "1"),  # the latest row's day
            paid("2027-01-03", "2"),  # the day after it
            paid("2027-01-06", "4"),  # today
            paid("2027-01-07", "8"),  # tomorrow
        ],
        key=key,
        start=None if start is None else start.isoformat(),
        today="2027-01-06",
    )
    assert found.total == D(7)
    assert sum(p.amount for p in found.periods) == D(7)
    assert found.end == date(2027, 1, 6)
    assert found.later


@pytest.mark.parametrize("key", ["1m", "6m", "1y"])
def test_the_range_still_starts_from_the_latest_row(key: str) -> None:
    start = start_of(key, date(2027, 1, 2))
    assert start is not None
    found = counted(
        [
            paid((start - timedelta(days=1)).isoformat(), "1"),
            paid(start.isoformat(), "2"),
        ],
        key=key,
        start=start.isoformat(),
        today="2027-03-01",
    )
    assert found.total == D(2)
    # Longer than the range's label, so the page is given both ends to say.
    assert (found.begin, found.end) == (start, date(2027, 3, 1))


def test_dividends_after_the_latest_row_make_their_own_bar() -> None:
    found = counted(
        [paid("2027-01-02", "2"), paid("2027-02-03", "6")], today="2027-02-03"
    )
    assert [(p.label, p.amount, p.bar) for p in found.periods] == [
        ("Feb 2027", D(6), "100.00%"),
        ("Jan 2027", D(2), "33.33%"),
    ]
    assert not found.later


def test_all_goes_by_year_once_today_makes_it_long() -> None:
    found = counted(
        [paid("2027-01-05", "7")],
        key="all",
        start=None,
        first="2025-02-01",
        today="2027-02-01",
    )
    assert [p.label for p in found.periods] == ["2027"]


def test_a_row_dated_after_today_still_ends_the_dividends() -> None:
    found = counted([paid("2027-01-02", "3")], today="2027-01-01")
    assert found.total == D(3)
    assert found.end == date(2027, 1, 2)


def test_all_counts_dividends_from_before_the_rows_began() -> None:
    found = counted(
        [paid("2019-05-01", "7")], key="all", start=None, first="2026-12-01"
    )
    assert [(p.label, p.amount) for p in found.periods] == [("2019", D(7))]


def test_all_goes_by_month_up_to_two_years() -> None:
    found = counted(
        [paid("2025-02-01", "7")], key="all", start=None, first="2026-12-01"
    )
    assert [p.label for p in found.periods] == ["Feb 2025"]


def test_a_month_is_split_into_weeks() -> None:
    found = counted(
        [
            paid("2026-12-27", "2"),  # a Sunday
            paid("2026-12-28", "3"),  # a Monday
            paid("2027-01-02", "2"),
        ],
        key="1m",
        start="2026-12-02",
    )
    assert [(p.label, p.amount) for p in found.periods] == [
        ("Week of 28 Dec 2026", D(5)),
        ("Week of 21 Dec 2026", D(2)),
    ]


def test_foreign_dividends_are_converted_and_the_periods_add_up() -> None:
    # Each is 0.005 in S$: rounded one by one they would come to 0.03, but the
    # summary rounds the whole, 0.015, to 0.02.
    found = counted(
        [paid(f"2026-0{month}-01", "0.01", "USD") for month in (3, 4, 5)],
        rates={"USD": D("0.5")},
    )
    assert found.total == D("0.02")
    assert sum(p.amount for p in found.periods) == found.total
    assert found.foreign


def test_each_dividend_is_converted_at_its_own_day() -> None:
    book = RateBook(
        {"USD": [(date(2026, 3, 2), D("1.40")), (date(2026, 5, 4), D("1.30"))]}
    )
    found = income(
        [
            paid("2026-03-02", "10", "USD"),
            paid("2026-04-01", "10", "USD"),  # no rate in the week before
            paid("2026-05-05", "10", "USD"),
        ],
        book,
        "1y",
        date(2026, 1, 2),
        date(2026, 1, 2),
        date(2027, 1, 2),
        date(2027, 1, 2),
    )
    assert [p.amount for p in found.periods] == [D(13), D(13), D(14)]
    assert (found.total, found.at_latest, found.fallback) == (D(40), 1, ["USD"])


def test_a_currency_with_no_rate_is_left_out_and_named() -> None:
    found = counted([paid("2026-03-01", "9", "TWD"), paid("2026-04-01", "3")])
    assert found.total == D(3)
    assert [p.label for p in found.periods] == ["Apr 2026"]
    assert found.left_out == ["TWD"]
    assert not found.foreign


def test_a_currency_with_no_rate_is_not_named_outside_the_range() -> None:
    assert counted([paid("2020-03-01", "9", "TWD")]).left_out == []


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


def test_a_flat_series_has_three_marks_round_it() -> None:
    assert ticks(D(100), D(100)) == [D(90), D(100), D(110)]
    assert ticks(D("-100"), D("-100")) == [D(-110), D(-100), D(-90)]


def test_nothing_but_noughts_has_no_mark_below_nought() -> None:
    assert ticks(D(0), D(0)) == [D(0), D(1), D(2)]


def test_no_mark_is_negative_when_nothing_is() -> None:
    assert ticks(D(0), D("0.5"))[0] == 0


@pytest.mark.parametrize(
    ("low", "high"),
    [("1000000", "1000025"), ("12345678.90", "12345678.90"), ("5000", "5001")],
)
def test_no_two_marks_read_alike(low: str, high: str) -> None:
    marks = ticks(D(low), D(high))
    assert marks[0] <= D(low)
    assert D(high) <= marks[-1]
    assert len({fmt_axis(mark, "S$") for mark in marks}) == len(marks)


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


def test_the_glance_is_the_year_to_the_latest_row() -> None:
    rows = [day("2025-01-01"), day("2026-01-02"), day("2027-01-02", "120")]
    found = glance(rows, date(2027, 1, 2))
    assert found
    assert found.chart == chart(rows[1:])
    assert found.whole_year
    assert found.current


@pytest.mark.parametrize(
    ("dates", "first", "whole_year"),
    [
        # The year begins on 2 Jan 2026: seven days after it still counts.
        (["2026-01-09", "2027-01-02"], date(2026, 1, 9), True),
        (["2026-01-10", "2027-01-02"], date(2026, 1, 10), False),
        # Rows from before the year do not make what is drawn a year.
        (["2025-12-20", "2026-12-28", "2027-01-02"], date(2026, 12, 28), False),
        (["2026-01-01", "2026-12-28", "2027-01-02"], date(2026, 12, 28), False),
    ],
)
def test_a_glance_is_a_whole_year_by_what_it_draws(
    dates: list[str], first: date, whole_year: bool
) -> None:
    found = glance([day(d) for d in dates], date(2027, 1, 2))
    assert found
    assert found.chart.first == first
    assert found.whole_year is whole_year


@pytest.mark.parametrize(
    ("today", "current"),
    [
        (date(2027, 1, 1), True),  # a row dated after today
        (date(2027, 1, 9), True),
        (date(2027, 1, 10), False),
    ],
)
def test_a_glance_is_current_for_a_week(today: date, current: bool) -> None:
    found = glance([day("2026-01-02"), day("2027-01-02")], today)
    assert found
    assert found.current is current


@pytest.mark.parametrize("rows", [[], [day("2027-01-02")]])
def test_there_is_no_glance_without_two_days(rows: list[Day]) -> None:
    assert glance(rows, date(2027, 1, 2)) is None


def test_a_glance_draws_every_day_of_its_year() -> None:
    start = date(2026, 1, 2)
    rows = [day(str(start + timedelta(days=n)), str(n)) for n in range(366)]
    found = glance(rows, date(2027, 1, 2))
    assert found
    assert found.chart == chart(rows)


@pytest.mark.parametrize(
    ("amount", "shown"),
    [
        ("0", "S$ 0"),
        ("500", "S$ 500"),
        ("2500", "S$ 2.5k"),
        ("150000", "S$ 150k"),
        ("1250000", "S$ 1.25m"),
        ("1234567.89", "S$ 1.235m"),
        ("12345.6789", "S$ 12.346k"),
        ("-2000", "−S$ 2k"),
    ],
)
def test_the_axis_is_written_short(amount: str, shown: str) -> None:
    assert fmt_axis(D(amount), "S$") == shown
