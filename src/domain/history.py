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

from setup.money import shown_gain

# The months each range reaches back; None for all of it.
RANGES: dict[str, int | None] = {"1m": 1, "6m": 6, "1y": 12, "all": None}
DEFAULT_RANGE = "1y"

# The most rows a chart is drawn from.
SAMPLE_LIMIT = 240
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
    dividends_collected: Decimal  # the running total on that day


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
    baseline: Day | None  # the last row before it
    start: dt.date | None  # where the range begins, whether or not rows do


def window(rows: Sequence[Day], key: str) -> Window:
    """The range ends at the latest row, not today. ``rows`` are oldest first."""
    start = start_of(key, rows[-1].date) if rows else None
    if start is None:
        return Window(list(rows), None, None)
    before = [row for row in rows if row.date < start]
    return Window(list(rows[len(before) :]), before[-1] if before else None, start)


def gain(row: Day) -> Decimal:
    return shown_gain(row.value, row.cost)


def gain_ratio(row: Day) -> Decimal | None:
    return (row.value - row.cost) / row.cost if row.cost else None


def sample(rows: Sequence[Day], limit: int = SAMPLE_LIMIT) -> list[Day]:
    """At most ``limit`` rows: the first, the last, and of each equal span of
    dates between them the lowest and the highest value, so that a dip is kept.
    """
    if len(rows) <= limit:
        return list(rows)
    spans = (limit - 2) // 2
    first = rows[0].date
    length = (rows[-1].date - first).days + 1
    grouped: dict[int, list[Day]] = {}
    for row in rows[1:-1]:
        grouped.setdefault((row.date - first).days * spans // length, []).append(row)
    kept = [rows[0]]
    for group in grouped.values():
        low = min(group, key=lambda row: row.value)
        high = max(group, key=lambda row: row.value)
        kept += sorted({low, high}, key=lambda row: row.date)
    kept.append(rows[-1])
    return kept


@dataclass(frozen=True)
class Period:
    label: str
    amount: Decimal  # negative where the running total went down
    bar: str  # its size against the largest, as an SVG percentage


def _week(day: dt.date) -> tuple[dt.date, str]:
    monday = day - dt.timedelta(days=day.weekday())
    return monday, f"Week of {monday.day} {monday:%b %Y}"


def _month(day: dt.date) -> tuple[dt.date, str]:
    return day.replace(day=1), f"{day:%b %Y}"


def _year(day: dt.date) -> tuple[dt.date, str]:
    return dt.date(day.year, 1, 1), str(day.year)


def _period_of(
    rows: Sequence[Day], key: str
) -> Callable[[dt.date], tuple[dt.date, str]]:
    if key == "1m":
        return _week
    if key == "all" and rows:
        first, last = rows[0].date, rows[-1].date
        months = (last.year - first.year) * 12 + last.month - first.month
        if months >= _MONTHS_SHOWN:
            return _year
    return _month


def dividends(rows: Sequence[Day], baseline: Day | None, key: str) -> list[Period]:
    """What the running total of dividends rose (or fell) by in each period,
    newest first. A change counts on the day of the first row to show it. With
    no earlier row, the first row is the starting point and counts nothing.
    A period with no row is not listed.
    """
    period_of = _period_of(rows, key)
    counted = [baseline, *rows] if baseline else list(rows)
    sums: dict[tuple[dt.date, str], Decimal] = {}
    for before, row in pairwise(counted):
        period = period_of(row.date)
        change = shown_gain(row.dividends_collected, before.dividends_collected)
        sums[period] = sums.get(period, Decimal(0)) + change
    largest = max((abs(amount) for amount in sums.values()), default=Decimal(0))

    def bar(amount: Decimal) -> str:
        part = abs(amount) / largest * 100 if largest else Decimal(0)
        return f"{part.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)}%"

    return [
        Period(label, amount, bar(amount))
        for (_, label), amount in sorted(sums.items(), reverse=True)
    ]


def ticks(low: Decimal, high: Decimal) -> list[Decimal]:
    """Round figures, evenly spaced, from at or below ``low`` to at or above
    ``high``: at most five steps, and one more where an end needs it."""
    if high == low:
        half = (abs(high) / 10 or Decimal(1)) / 2
        low, high = low - half, high + half
    rough = (high - low) / 5
    unit = Decimal(1).scaleb(rough.adjusted())
    step = next(
        unit * size
        for size in map(Decimal, ("1", "2", "2.5", "5", "10"))
        if unit * size >= rough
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
    )
