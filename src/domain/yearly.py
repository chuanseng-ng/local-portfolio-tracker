"""The yearly page's figures: dividends and realised gains by year and market.

They are read off each instrument's ledger, so they follow its weighted-average
rule, and are converted as the summary converts: one latest rate a currency,
here given by market.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from domain.ledger import Txn, replay
from setup.money import shown_gain

_ZERO = Decimal(0)
# The narrowest bar of a figure that is not nothing, as a percentage.
_LEAST_BAR = Decimal("0.50")
_HUNDREDTH = Decimal("0.01")
_KINDS = ("dividends", "realised")


@dataclass(frozen=True)
class Figure:
    native: Decimal  # in the market's currency, unrounded
    base: Decimal | None  # in S$ to cents; None without a rate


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


@dataclass(frozen=True)
class Report:
    years: list[Year]  # newest first
    dividends: Decimal  # all years, as the summary has them, to cents
    realised: Decimal
    left_out: list[str]  # markets with a figure and no rate


Cells = dict[tuple[str, int, str], Decimal]  # (kind, year, market) to amount


def _gather(
    instruments: Sequence[tuple[str, Sequence[Txn]]],
) -> tuple[Cells, dict[tuple[str, str], Decimal]]:
    """What each year of each market made, and each market in all: the latter
    added up instrument by instrument, as the summary adds positions."""
    cells: Cells = {}
    whole: dict[tuple[str, str], Decimal] = {}  # (kind, market)
    for market, txns in instruments:
        final = None
        for txn, before, after in replay(txns):
            final = after
            if txn.type == "Sell":
                kind, amount = "realised", after.realised - before.realised
            elif txn.type == "Div":
                kind, amount = "dividends", after.dividends - before.dividends
            else:
                continue
            key = (kind, txn.date.year, market)
            cells[key] = cells.get(key, _ZERO) + amount
        if final:
            for kind, amount in zip(
                _KINDS, (final.dividends, final.realised), strict=True
            ):
                whole[kind, market] = whole.get((kind, market), _ZERO) + amount
    return cells, whole


def _converted(
    cells: Cells, kind: str, rates: Mapping[str, Decimal], grand: Decimal
) -> dict[tuple[int, str], Decimal]:
    """The S$ of each rated cell, as the step it makes in a running total that
    is rounded to cents, so that the cells add up to ``grand`` as it is shown."""
    keys = sorted(
        (year, market)
        for found, year, market in cells
        if found == kind and market in rates
    )
    steps: dict[tuple[int, str], Decimal] = {}
    running = _ZERO
    for year, market in keys:
        before = running
        running += cells[kind, year, market] * rates[market]
        if (year, market) == keys[-1]:
            running = grand
        steps[year, market] = shown_gain(running, before)
    return steps


def _bar(amount: Decimal | None, largest: Decimal) -> str:
    part = abs(amount) / largest * 100 if amount else _ZERO
    if part:
        part = max(part, _LEAST_BAR)
    return f"{part.quantize(_HUNDREDTH, rounding=ROUND_HALF_UP)}%"


def report(
    instruments: Sequence[tuple[str, Sequence[Txn]]],
    rates: Mapping[str, Decimal],
    markets: Sequence[str],
) -> Report:
    """``instruments`` are (market code, transactions); ``rates`` is what one
    unit of each market's currency is worth in S$, by market code, a market with
    none left out; ``markets`` is the order they are shown in."""
    cells, whole = _gather(instruments)
    grand = {
        kind: sum(
            (
                whole.get((kind, market), _ZERO) * rates[market]
                for market in markets
                if market in rates
            ),
            _ZERO,
        )
        for kind in _KINDS
    }
    base = {kind: _converted(cells, kind, rates, grand[kind]) for kind in _KINDS}

    def figure(kind: str, year: int, market: str) -> Figure | None:
        native = cells.get((kind, year, market))
        if native is None:
            return None
        return Figure(native, base[kind].get((year, market)))

    def total(kind: str, lines: Sequence[Figure | None]) -> Decimal | None:
        found = [line for line in lines if line]
        rated = [line.base for line in found if line.base is not None]
        if found and not rated:
            return None
        return sum(rated, Decimal("0.00"))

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
        drawn.append(
            (
                year,
                total("dividends", [line.dividends for line in lines]),
                total("realised", [line.realised for line in lines]),
                lines,
            )
        )
    largest = max(
        (abs(amount) for _, *amounts, _ in drawn for amount in amounts if amount),
        default=_ZERO,
    )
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
                    line.market_code for line in lines if line.market_code not in rates
                ],
            )
            for year, dividends, realised, lines in drawn
        ],
        dividends=shown_gain(grand["dividends"], _ZERO),
        realised=shown_gain(grand["realised"], _ZERO),
        left_out=[
            market
            for market in markets
            if market not in rates and any(m == market for _, _, m in cells)
        ],
    )
