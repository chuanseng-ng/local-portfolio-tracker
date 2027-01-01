"""Where the parts of a cost-against-value bar go, as SVG percentages.

Every bar on a page shares one scale: the largest cost or value on it is the
full width. Positions are rounded first and widths taken between them, so that
no part ever reaches past the end.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

_ZERO = Decimal("0.00")
_FULL = Decimal(100)


@dataclass(frozen=True)
class Segment:
    x: str
    width: str


@dataclass(frozen=True)
class Bar:
    ink: str  # width of the solid part, from zero
    cost: str  # where the cost marker stands
    gain: Segment | None  # from the cost up to the value
    loss: Segment | None  # from the value up to the cost


def _position(amount: Decimal, scale: Decimal) -> Decimal:
    if not scale:
        return _ZERO
    return (amount / scale * _FULL).quantize(_ZERO, rounding=ROUND_HALF_UP)


def _percent(position: Decimal) -> str:
    return f"{position:f}%"


def _between(start: Decimal, end: Decimal) -> Segment | None:
    if end <= start:
        return None
    return Segment(_percent(start), _percent(end - start))


def _bar(cost: Decimal, value: Decimal | None, scale: Decimal) -> Bar:
    paid = _position(cost, scale)
    worth = paid if value is None else _position(value, scale)
    return Bar(
        ink=_percent(min(paid, worth)),
        cost=_percent(paid),
        gain=_between(paid, worth),
        loss=_between(worth, paid),
    )


def layout(figures: Sequence[tuple[Decimal, Decimal | None]]) -> list[Bar]:
    """A bar for each (cost, value); the value is None when there is no price."""
    scale = max(
        (max(cost, value or cost) for cost, value in figures), default=Decimal(0)
    )
    return [_bar(cost, value, scale) for cost, value in figures]
