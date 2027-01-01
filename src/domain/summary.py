"""Totals per market bucket, converted to the base currency."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from decimal import Decimal

from domain.ledger import Valuation


@dataclass(frozen=True)
class Bucket:
    label: str
    market_code: str  # empty for the total
    cost: Decimal
    value: Decimal
    unrealised: Decimal
    realised: Decimal
    dividends: Decimal
    expected_annual_dividends: Decimal
    unpriced_count: int


def _sum(amounts: Iterable[Decimal]) -> Decimal:
    return sum(amounts, Decimal(0))


def bucket_for_market(
    label: str,
    market_code: str,
    valuations: Sequence[Valuation],
    rate_to_base: Decimal,
) -> Bucket:
    """Add up one market.

    A holding without a price is counted in ``unpriced_count`` and left out of
    cost, value, unrealised and expected annual dividends alike, so that
    value - cost == unrealised and yield (expected / cost) compares like with
    like. Its realised gain and dividends collected are history and stay in.

    Provisional: one latest rate converts every figure, including cost,
    realised gains and dividends. The importer plan checks this against the
    sheet; it is the only place that converts.
    """
    priced = [v for v in valuations if v.market_value is not None]
    unpriced = [v for v in valuations if v.market_value is None and v.position.units]

    def to_base(amounts: Iterable[Decimal]) -> Decimal:
        return _sum(amounts) * rate_to_base

    return Bucket(
        label=label,
        market_code=market_code,
        cost=to_base(v.position.cost for v in priced),
        value=to_base(v.market_value for v in priced if v.market_value is not None),
        unrealised=to_base(v.unrealised for v in priced if v.unrealised is not None),
        realised=to_base(v.position.realised for v in valuations),
        dividends=to_base(v.position.dividends for v in valuations),
        expected_annual_dividends=to_base(v.expected_annual_dividends for v in priced),
        unpriced_count=len(unpriced),
    )


def totals(buckets: Sequence[Bucket]) -> Bucket:
    """Add up buckets that are already in the base currency."""
    return Bucket(
        label="Total",
        market_code="",
        cost=_sum(b.cost for b in buckets),
        value=_sum(b.value for b in buckets),
        unrealised=_sum(b.unrealised for b in buckets),
        realised=_sum(b.realised for b in buckets),
        dividends=_sum(b.dividends for b in buckets),
        expected_annual_dividends=_sum(b.expected_annual_dividends for b in buckets),
        unpriced_count=sum(b.unpriced_count for b in buckets),
    )
