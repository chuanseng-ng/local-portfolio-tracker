"""Position maths for one instrument: weighted average cost.

Pure functions over Decimals, in the instrument's own currency. The only
rounding is of the units left by a split.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import dataclass, replace
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, localcontext
from typing import Literal

from setup.money import fmt_units

_ZERO = Decimal(0)
_UNIT_STEP = Decimal("0.00000001")  # the finest amount that can be entered


@dataclass(frozen=True)
class Txn:
    id: int | None  # None until saved
    date: date
    type: Literal["Buy", "Sell", "Div", "Split"]
    units: Decimal
    price: Decimal  # per unit; for Div the payout per unit
    fees: Decimal
    split_ratio: Decimal | None
    # The terms the ratio was typed as; the sums use the ratio alone.
    split_new: Decimal | None = None
    split_old: Decimal | None = None


@dataclass(frozen=True)
class Position:
    units: Decimal
    cost: Decimal
    realised: Decimal
    dividends: Decimal

    @property
    def avg_cost(self) -> Decimal | None:
        return self.cost / self.units if self.units else None


@dataclass(frozen=True)
class Valuation:
    position: Position
    last_price: Decimal | None
    price_source: Literal["manual", "feed"] | None
    market_value: Decimal | None
    unrealised: Decimal | None
    unrealised_pct: Decimal | None
    expected_annual_dividends: Decimal
    yield_on_cost: Decimal | None


class LedgerError(ValueError):
    """A transaction that cannot follow the ones before it.

    ``txn_index`` is its place in the sequence given to ``compute_position``
    (0 for ``apply``).
    """

    txn_index: int
    message: str

    def __init__(self, message: str, txn_index: int = 0) -> None:
        super().__init__(message)
        self.message = message
        self.txn_index = txn_index


def _sell(position: Position, txn: Txn) -> Position:
    if txn.units > position.units:
        raise LedgerError(
            f"Cannot sell {fmt_units(txn.units)} units: only "
            f"{fmt_units(position.units)} held on {txn.date.day} {txn.date:%b %Y}"
        )
    proceeds = txn.units * txn.price - txn.fees
    if txn.units == position.units:
        removed = position.cost  # exactly, so a closed position keeps no dust
    else:
        # Multiply first: the division is then the only inexact step.
        removed = position.cost * txn.units / position.units
    return replace(
        position,
        units=position.units - txn.units,
        cost=position.cost - removed,
        realised=position.realised + proceeds - removed,
    )


def _split_units(units: Decimal, ratio: Decimal) -> Decimal:
    """Units after a split, to 8 places so that what is shown can be sold."""
    with localcontext() as context:
        context.prec = 100  # a large holding must not overflow the rounding
        return (units * ratio).quantize(_UNIT_STEP, rounding=ROUND_HALF_UP)


def apply(position: Position, txn: Txn) -> Position:
    """Return the position after one more transaction."""
    match txn.type:
        case "Buy":
            return replace(
                position,
                units=position.units + txn.units,
                cost=position.cost + txn.units * txn.price + txn.fees,
            )
        case "Sell":
            return _sell(position, txn)
        case "Div":
            return replace(
                position, dividends=position.dividends + txn.units * txn.price
            )
        case "Split":
            if txn.split_ratio is None or txn.split_ratio <= 0:
                raise LedgerError("Split ratio must be more than 0")
            return replace(
                position, units=_split_units(position.units, txn.split_ratio)
            )
        case _:
            raise LedgerError(f"Unknown transaction type: {txn.type}")


def replay(txns: Sequence[Txn]) -> Iterator[tuple[Txn, Position, Position]]:
    """Each transaction with the position before and after it, in (date, id)
    order; unsaved rows go last on their day."""
    ordered = sorted(
        enumerate(txns),
        key=lambda item: (item[1].date, item[1].id is None, item[1].id or 0),
    )
    position = Position(_ZERO, _ZERO, _ZERO, _ZERO)
    for index, txn in ordered:
        try:
            after = apply(position, txn)
        except LedgerError as error:
            raise LedgerError(error.message, index) from None
        yield txn, position, after
        position = after


def compute_position(txns: Sequence[Txn]) -> Position:
    """The position after a whole history, replayed as ``replay`` orders it."""
    position = Position(_ZERO, _ZERO, _ZERO, _ZERO)
    for _, _, after in replay(txns):
        position = after
    return position


def value(
    position: Position,
    manual_price: Decimal | None,
    feed_price: Decimal | None,
    annual_dividend_per_unit: Decimal | None,
) -> Valuation:
    """Price a position; with no price there is no value.

    ``domain.pricing.choose_price`` decides between the two by their dates and
    the caller passes only that one. Given both here, undated, it is the manual
    one, as on a tie.
    """
    last_price: Decimal | None = None
    source: Literal["manual", "feed"] | None = None
    if manual_price is not None:
        last_price, source = manual_price, "manual"
    elif feed_price is not None:
        last_price, source = feed_price, "feed"

    market_value = unrealised = unrealised_pct = None
    if last_price is not None:
        market_value = position.units * last_price
        unrealised = market_value - position.cost
        if position.cost:
            unrealised_pct = unrealised / position.cost

    expected = _ZERO
    if annual_dividend_per_unit is not None:
        expected = position.units * annual_dividend_per_unit
    # Nothing expected is a yield of nothing; without a cost there is no yield.
    yield_on_cost = expected / position.cost if position.cost else None

    return Valuation(
        position=position,
        last_price=last_price,
        price_source=source,
        market_value=market_value,
        unrealised=unrealised,
        unrealised_pct=unrealised_pct,
        expected_annual_dividends=expected,
        yield_on_cost=yield_on_cost,
    )
