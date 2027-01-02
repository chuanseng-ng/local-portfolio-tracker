"""The yearly page's figures: dividends and realised gains by year and market.

They are read off each instrument's ledger, so they follow its weighted-average
rule, and are converted as the summary converts: each dividend and sale at the
rate of its own day.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from domain.conversion import RateBook
from domain.earned import Event, Kind, add_up, events
from domain.ledger import Txn
from setup.money import shown_gain

_ZERO = Decimal(0)
# The narrowest bar of a figure that is not nothing, as a percentage.
_LEAST_BAR = Decimal("0.50")
_HUNDREDTH = Decimal("0.01")
_KINDS: tuple[Kind, ...] = ("dividends", "realised")


@dataclass(frozen=True)
class Figure:
    native: Decimal  # in the market's currency, unrounded
    base: Decimal | None  # in S$ to cents; None without a rate
    at_latest: int = 0  # entries converted at the latest rate for want of one


@dataclass(frozen=True)
class Line:
    """One market in one year; None where it had no entry of that sort."""

    market_code: str
    dividends: Figure | None
    realised: Figure | None


@dataclass(frozen=True)
class Year:
    year: int
    # In S$; None where all there was is in a currency without a rate.
    dividends: Decimal | None
    realised: Decimal | None
    dividends_bar: str  # against the largest yearly figure of the page
    realised_bar: str  # its size, gain or loss
    lines: list[Line]
    left_out: list[str]  # markets of this year that have no rate
    dividends_left_out: list[str]  # those of them with a dividend
    realised_left_out: list[str]  # those of them with a sale or an expiry
    at_latest: int  # entries of the year converted at the latest rate


@dataclass(frozen=True)
class Report:
    years: list[Year]  # newest first
    # All years, as the summary has them, to cents; None as for a year.
    dividends: Decimal | None
    realised: Decimal | None
    left_out: list[str]  # markets with a figure and no rate
    dividends_left_out: list[str]
    realised_left_out: list[str]
    at_latest: int  # entries converted at the latest rate
    fallback: list[str]  # the markets they are in


def _cents(amount: Decimal) -> Decimal:
    """``amount`` as every page rounds it."""
    return shown_gain(amount, _ZERO)


def _bar(amount: Decimal | None, largest: Decimal) -> str:
    part = abs(amount) / largest * 100 if amount else _ZERO
    if part:
        part = max(part, _LEAST_BAR)
    return f"{part.quantize(_HUNDREDTH, rounding=ROUND_HALF_UP)}%"


def report(
    instruments: Sequence[tuple[str, Sequence[Txn]]],
    currencies: Mapping[str, str],
    book: RateBook,
    markets: Sequence[str],
) -> Report:
    """``instruments`` are (market code, transactions); ``currencies`` is each
    market's; ``markets`` is the order they are shown in."""
    # Each market's events, instrument by instrument as the summary adds them.
    earned: dict[str, list[Event]] = {market: [] for market in markets}
    for market, txns in instruments:
        earned.setdefault(market, []).extend(events(txns))
    cells: dict[tuple[Kind, int, str], list[Event]] = {}
    for market in markets:
        for event in earned[market]:
            cells.setdefault((event.kind, event.date.year, market), []).append(event)
    sums = {
        key: add_up(found, currencies[key[2]], book) for key, found in cells.items()
    }
    unrated = {market for (_, _, market), each in sums.items() if each.base is None}

    def figure(kind: Kind, year: int, market: str) -> Figure | None:
        found = sums.get((kind, year, market))
        if found is None:
            return None
        base = None if found.base is None else _cents(found.base)
        return Figure(found.native, base, found.at_latest)

    def total(kind: Kind, year: int) -> Decimal | None:
        """From the exact amounts, not from the rounded cells."""
        found = [sums[kind, year, m] for m in markets if (kind, year, m) in sums]
        rated = [each.base for each in found if each.base is not None]
        if found and not rated:
            return None
        return _cents(sum(rated, _ZERO))

    def whole_total(kind: Kind) -> Decimal | None:
        """Added up market by market, as the summary adds its buckets."""
        found = [
            add_up([e for e in earned[m] if e.kind == kind], currencies[m], book)
            for m in markets
            if any(e.kind == kind for e in earned[m])
        ]
        rated = [each.base for each in found if each.base is not None]
        if found and not rated:
            return None
        return _cents(sum(rated, _ZERO))

    def without_rate(kind: Kind) -> list[str]:
        """The markets with a figure of ``kind`` and no rate, in the order shown."""
        found = {market for each, _, market in cells if each == kind}
        return [market for market in markets if market in found & unrated]

    drawn = []
    for year in sorted({year for _, year, _ in cells}, reverse=True):
        lines = [
            Line(
                market,
                figure("dividends", year, market),
                figure("realised", year, market),
            )
            for market in markets
            if any((kind, year, market) in cells for kind in _KINDS)
        ]
        drawn.append((year, total("dividends", year), total("realised", year), lines))
    largest = max(
        (abs(amount) for _, *amounts, _ in drawn for amount in amounts if amount),
        default=_ZERO,
    )
    at_latest = {key: each.at_latest for key, each in sums.items() if each.at_latest}
    return Report(
        years=[
            Year(
                year=year,
                dividends=dividends,
                realised=realised,
                dividends_bar=_bar(dividends, largest),
                realised_bar=_bar(realised, largest),
                lines=lines,
                left_out=[
                    line.market_code for line in lines if line.market_code in unrated
                ],
                dividends_left_out=[
                    line.market_code
                    for line in lines
                    if line.dividends and line.market_code in unrated
                ],
                realised_left_out=[
                    line.market_code
                    for line in lines
                    if line.realised and line.market_code in unrated
                ],
                at_latest=sum(n for key, n in at_latest.items() if key[1] == year),
            )
            for year, dividends, realised, lines in drawn
        ],
        dividends=whole_total("dividends"),
        realised=whole_total("realised"),
        left_out=[market for market in markets if market in unrated],
        dividends_left_out=without_rate("dividends"),
        realised_left_out=without_rate("realised"),
        at_latest=sum(at_latest.values()),
        fallback=[m for m in markets if any(key[2] == m for key in at_latest)],
    )
