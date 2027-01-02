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
    *,
    realised: Decimal | None = None,
    dividends: Decimal | None = None,
) -> Bucket:
    """Add up one market.

    A holding without a price is counted in ``unpriced_count`` and left out of
    cost, value, unrealised and expected annual dividends alike, so that
    value - cost == unrealised and yield (expected / cost) compares like with
    like. Its realised gain and dividends collected are history and stay in.

    ``rate_to_base`` is the latest rate, for what is true now. ``realised`` and
    ``dividends`` are already in the base currency, each entry at the rate of
    its day (``domain.earned``); left out, as for a page in the market's own
    currency, they are added up here like the rest.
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
        realised=to_base(v.position.realised for v in valuations)
        if realised is None
        else realised,
        dividends=to_base(v.position.dividends for v in valuations)
        if dividends is None
        else dividends,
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
