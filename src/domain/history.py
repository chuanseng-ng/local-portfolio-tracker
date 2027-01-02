"""The history page's figures, from the daily rows.

Money stays Decimal throughout; floats appear only as places on the chart.
"""

from __future__ import annotations

import calendar
import datetime as dt
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from decimal import ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP, Decimal
from itertools import pairwise

from domain.conversion import BASE_CURRENCY, RateBook
from setup.money import shown_gain

# The months each range reaches back; None for all of it.
RANGES: dict[str, int | None] = {"1m": 1, "6m": 6, "1y": 12, "all": None}
DEFAULT_RANGE = "1y"

# The most rows a chart is drawn from: every day of a range of two years, and so
# of the summary's year, can be read off it.
SAMPLE_LIMIT = 800
# How far what the small one draws may fall short of the year's start, or of
# today, and still be said to reach it.
_GLANCE_LEEWAY = dt.timedelta(days=7)
# Months of history beyond which "All" counts dividends by year.
_MONTHS_SHOWN = 24

CHART_WIDTH = 1000
CHART_HEIGHT = 300


@dataclass(frozen=True)
class Day:
    """One row of history, as far as this page needs it."""

    date: dt.date
    cost: Decimal
    value: Decimal
    # False: it counted listed holdings only, without other holdings or cash.
    whole: bool = True


@dataclass(frozen=True)
class Dividend:
    """One dividend entry, in the currency it was paid in."""

    date: dt.date
    currency: str
    amount: Decimal


def range_of(text: str) -> str:
    return text if text in RANGES else DEFAULT_RANGE


def start_of(key: str, end: dt.date) -> dt.date | None:
    """The same day of the month that many months before ``end``, or that
    month's last day where it has no such day."""
    months = RANGES[key]
    if months is None:
        return None
    year, month = divmod(end.year * 12 + end.month - 1 - months, 12)
    month += 1
    return dt.date(year, month, min(end.day, calendar.monthrange(year, month)[1]))


@dataclass(frozen=True)
class Window:
    rows: list[Day]  # those in the range, oldest first
    start: dt.date | None  # where the range begins, whether or not rows do


def comparable(rows: Sequence[Day]) -> list[Day]:
    """The rows that can be drawn and compared with one another: those that
    count everything, or, where none does, all of them."""
    return [row for row in rows if row.whole] or list(rows)


def window(rows: Sequence[Day], key: str) -> Window:
    """The range's rows end at the latest row, not today, and it reaches back
    from there. ``rows`` are oldest first."""
    start = start_of(key, rows[-1].date) if rows else None
    if start is None:
        return Window(list(rows), None)
    return Window([row for row in rows if row.date >= start], start)


def gain(row: Day) -> Decimal:
    return shown_gain(row.value, row.cost)


def gain_ratio(row: Day) -> Decimal | None:
    """Gain on cost; none where cost is nothing or less, as it would not mean
    anything, or would point the wrong way."""
    return (row.value - row.cost) / row.cost if row.cost > 0 else None


# What is drawn, so what a span must not lose the ends of.
_DRAWN: tuple[Callable[[Day], Decimal], ...] = (
    lambda row: row.value,
    lambda row: row.cost,
    lambda row: row.value - row.cost,
)


def sample(rows: Sequence[Day], limit: int = SAMPLE_LIMIT) -> list[Day]:
    """At most ``limit`` rows: the first, the last, and of each equal span of
    dates between them the rows with the lowest and highest value, cost and
    gain, so that neither a dip nor a spike is lost.
    """
    if len(rows) <= limit:
        return list(rows)
    spans = (limit - 2) // (2 * len(_DRAWN))
    first = rows[0].date
    length = (rows[-1].date - first).days + 1
    grouped: dict[int, list[Day]] = {}
    for row in rows[1:-1]:
        grouped.setdefault((row.date - first).days * spans // length, []).append(row)
    kept = [rows[0]]
    for group in grouped.values():
        ends = {end(group, key=figure) for figure in _DRAWN for end in (min, max)}
        kept += sorted(ends, key=lambda row: row.date)
    kept.append(rows[-1])
    return kept


@dataclass(frozen=True)
class Period:
    label: str
    amount: Decimal  # in S$, to cents
    bar: str  # its size against the largest, as an SVG percentage


def _week(day: dt.date) -> tuple[dt.date, str]:
    monday = day - dt.timedelta(days=day.weekday())
    return monday, f"Week of {monday.day} {monday:%b %Y}"


def _month(day: dt.date) -> tuple[dt.date, str]:
    return day.replace(day=1), f"{day:%b %Y}"


def _year(day: dt.date) -> tuple[dt.date, str]:
    return dt.date(day.year, 1, 1), str(day.year)


def _period_of(
    first: dt.date, last: dt.date, key: str
) -> Callable[[dt.date], tuple[dt.date, str]]:
    if key == "1m":
        return _week
    months = (last.year - first.year) * 12 + last.month - first.month
    if key == "all" and months >= _MONTHS_SHOWN:
        return _year
    return _month


@dataclass(frozen=True)
class Income:
    """The dividends of a range, in S$."""

    periods: list[Period]  # newest first; only those with a dividend
    total: Decimal  # to cents, and what the periods add up to
    left_out: list[str]  # currencies with a dividend here and no rate
    foreign: bool  # some of what is counted was converted
    later: bool  # there are dividends dated after ``end``
    begin: dt.date  # the first day counted; with no start, the earliest known
    end: dt.date  # the last day counted
    at_latest: int  # dividends converted at the latest rate for want of one
    fallback: list[str]  # their currencies


def income(
    payments: Sequence[Dividend],
    book: RateBook,
    key: str,
    start: dt.date | None,
    first: dt.date,
    last: dt.date,
    today: dt.date,
) -> Income:
    """The dividends dated from ``start`` (None: from the beginning) to
    ``today``; ``first`` and ``last`` are the days of the earliest and latest
    rows in range. A row dated after ``today`` takes the end with it.

    They are converted as the summary converts its "dividends collected": each at
    the rate of the day it was paid, the sum rounded only to be shown.
    """
    end = max(last, today)
    within = sorted(
        (p for p in payments if (start is None or p.date >= start) and p.date <= end),
        key=lambda p: p.date,
    )
    counted = [
        (p, rate) for p in within if (rate := book.on(p.currency, p.date)) is not None
    ]
    earliest = min([first, *(p.date for p, _ in counted)])
    period_of = _period_of(earliest, end, key)
    sums: dict[tuple[dt.date, str], Decimal] = {}
    total = Decimal(0)  # in S$, unrounded
    for payment, rate in counted:
        before, total = total, total + payment.amount * rate.rate
        period = period_of(payment.date)
        # The step in the rounded running total, so that the periods add up.
        sums[period] = sums.get(period, Decimal(0)) + shown_gain(total, before)
    largest = max(sums.values(), default=Decimal(0))

    def bar(amount: Decimal) -> str:
        part = amount / largest * 100 if largest else Decimal(0)
        return f"{part.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)}%"

    return Income(
        periods=[
            Period(label, amount, bar(amount))
            for (_, label), amount in sorted(sums.items(), reverse=True)
        ],
        total=shown_gain(total, Decimal(0)),
        left_out=sorted(
            {p.currency for p in within} - {p.currency for p, _ in counted}
        ),
        foreign=any(p.currency != BASE_CURRENCY for p, _ in counted),
        later=any(p.date > end for p in payments),
        begin=earliest if start is None else start,
        end=end,
        at_latest=sum(not rate.of_the_day for _, rate in counted),
        fallback=sorted({p.currency for p, rate in counted if not rate.of_the_day}),
    )


def _resolution(low: Decimal, high: Decimal) -> Decimal:
    """The smallest difference an axis label can show, at three decimal places
    of its thousands or millions."""
    size = max(abs(low), abs(high))
    if size >= 1_000_000:
        return Decimal(1000)
    return Decimal(1) if size >= 1000 else Decimal("0.001")


def ticks(low: Decimal, high: Decimal) -> list[Decimal]:
    """Round figures, evenly spaced, from at or below ``low`` to at or above
    ``high``: at most five steps, and one more where an end needs it. A level
    series has three marks about it, and none below nought if it is nought."""
    finest = _resolution(low, high)
    if high == low:
        if not low:
            return [Decimal(0), Decimal(1), Decimal(2)]
        pad = max(Decimal(1).scaleb((abs(low) / 10).adjusted()), finest)
        return [low - pad, low, low + pad]
    rough = max((high - low) / 5, finest)
    unit = Decimal(1).scaleb(rough.adjusted())
    step = next(
        unit * size
        for size in map(Decimal, ("1", "2", "2.5", "5", "10"))
        if unit * size >= rough and not (unit * size) % finest
    )
    bottom = (low / step).to_integral_value(rounding=ROUND_FLOOR)
    top = (high / step).to_integral_value(rounding=ROUND_CEILING)
    return [step * n for n in range(int(bottom), int(top) + 1)]


@dataclass(frozen=True)
class Chart:
    """Places in a CHART_WIDTH by CHART_HEIGHT box, as SVG point lists."""

    value_points: str
    cost_points: str
    gain_areas: list[str]  # between the lines, where value is above cost
    loss_areas: list[str]
    labels: list[Decimal]  # the amounts at the ruled lines, top first
    first: dt.date
    middle: dt.date  # the date half way along
    last: dt.date
    # Each day drawn, in the order of the points, with its gain and gain on
    # cost: what the chart's readout shows.
    plotted: list[tuple[Day, Decimal, Decimal | None]]


Point = tuple[float, float]


@dataclass(frozen=True)
class _Node:
    x: float
    value: float
    cost: float
    side: int  # 1 above cost, -1 below, 0 where the lines meet


def _points(points: Sequence[Point]) -> str:
    return " ".join(f"{x:.1f},{y:.1f}" for x, y in points)


def _with_crossings(nodes: Sequence[_Node], differences: list[Decimal]) -> list[_Node]:
    found = [nodes[0]]
    for (a, b), (da, db) in zip(pairwise(nodes), pairwise(differences), strict=True):
        if a.side * b.side < 0:
            along = float(da / (da - db))
            x = a.x + along * (b.x - a.x)
            y = a.value + along * (b.value - a.value)
            found.append(_Node(x, y, y, 0))
        found.append(b)
    return found


def _area(run: Sequence[_Node]) -> str:
    outline = [(n.x, n.value) for n in run]
    outline += [(n.x, n.cost) for n in reversed(run)]
    kept: list[str] = []
    for point in _points(outline).split():
        if not kept or kept[-1] != point:
            kept.append(point)
    if len(kept) > 1 and kept[0] == kept[-1]:
        kept.pop()
    return " ".join(kept)


def _areas(nodes: Sequence[_Node]) -> dict[int, list[str]]:
    runs: list[tuple[int, list[_Node]]] = []
    for a, b in pairwise(nodes):
        side = a.side or b.side
        if runs and runs[-1][0] == side:
            runs[-1][1].append(b)
        else:
            runs.append((side, [a, b]))
    found: dict[int, list[str]] = {1: [], -1: []}
    for side, run in runs:
        if side:
            found[side].append(_area(run))
    return found


def chart(rows: Sequence[Day]) -> Chart | None:
    """Value and cost against the date; None until there are two days."""
    if len(rows) < 2:
        return None
    amounts = [amount for row in rows for amount in (row.value, row.cost)]
    marks = ticks(min(amounts), max(amounts))
    low, high = marks[0], marks[-1]
    first, last = rows[0].date, rows[-1].date
    length = (last - first).days

    def across(day: dt.date) -> float:
        return (day - first).days * CHART_WIDTH / length

    def up(amount: Decimal) -> float:
        return float((high - amount) / (high - low) * CHART_HEIGHT)

    differences = [row.value - row.cost for row in rows]
    nodes = [
        _Node(across(row.date), up(row.value), up(row.cost), (d > 0) - (d < 0))
        for row, d in zip(rows, differences, strict=True)
    ]
    areas = _areas(_with_crossings(nodes, differences))
    return Chart(
        value_points=_points([(n.x, n.value) for n in nodes]),
        cost_points=_points([(n.x, n.cost) for n in nodes]),
        gain_areas=areas[1],
        loss_areas=areas[-1],
        labels=marks[::-1],
        first=first,
        middle=first + dt.timedelta(days=length // 2),
        last=last,
        plotted=[(row, gain(row), gain_ratio(row)) for row in rows],
    )


@dataclass(frozen=True)
class Glance:
    """The summary's chart: the year to the latest row."""

    chart: Chart
    whole_year: bool  # what is drawn starts where the year does, or nearly
    current: bool  # the latest row is recent enough to speak of as now


def glance(rows: Sequence[Day], today: dt.date) -> Glance | None:
    """``rows`` are oldest first, and may reach back further than the year."""
    found = window(comparable(rows), "1y")
    drawn = chart(sample(found.rows))
    if drawn is None or found.start is None:
        return None
    return Glance(
        drawn,
        drawn.first - found.start <= _GLANCE_LEEWAY,
        today - drawn.last <= _GLANCE_LEEWAY,
    )
