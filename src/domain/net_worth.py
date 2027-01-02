"""Everything the owner has, in the base currency, added up.

``invested`` is the listed holdings, the other holdings and the cash: what the
spreadsheet calls Total, and what a row of history records. CPF and SRS come on
top of it in ``with_retirement``.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from domain.cash import cents
from domain.conversion import BASE_CURRENCY
from repository.other_assets import KINDS, RetirementBalance, UnlistedFund

# A figure older than this is "not updated lately".
STALE_AFTER = timedelta(days=90)


@dataclass(frozen=True)
class Bucket:
    cost: Decimal
    value: Decimal


@dataclass(frozen=True)
class NetWorth:
    listed: Bucket
    unlisted: Bucket
    cash: Decimal
    retirement: Decimal
    left_out: tuple[str, ...]  # other holdings with no rate
    stale: tuple[str, ...]  # names not updated in over 90 days
    # The parts of ``unlisted``, by type in the order of the labels; only types
    # with something counted in them.
    kinds: tuple[tuple[str, Bucket], ...] = ()

    @property
    def invested_cost(self) -> Decimal:
        return self.listed.cost + self.unlisted.cost + self.cash

    @property
    def invested_value(self) -> Decimal:
        return self.listed.value + self.unlisted.value + self.cash

    @property
    def with_retirement(self) -> Decimal:
        return self.invested_value + self.retirement


def is_stale(as_of: date, today: date) -> bool:
    return today - as_of > STALE_AFTER


def converted(
    fund: UnlistedFund, rates: Mapping[str, Decimal]
) -> tuple[Bucket, Decimal] | None:
    """A fund's cost and value in the base currency, each to cents, and the rate
    used; None when there is no rate for its currency.
    """
    rate = Decimal(1) if fund.currency == BASE_CURRENCY else rates.get(fund.currency)
    if rate is None:
        return None
    return Bucket(cents(fund.cost * rate), cents(fund.value * rate)), rate


def _sum(buckets: Sequence[Bucket]) -> Bucket:
    return Bucket(
        sum((b.cost for b in buckets), Decimal(0)),
        sum((b.value for b in buckets), Decimal(0)),
    )


def net_worth(
    listed: Bucket,
    funds: Sequence[UnlistedFund],
    balances: Sequence[RetirementBalance],
    cash: Decimal,
    rates: Mapping[str, Decimal],
    today: date,
) -> NetWorth:
    """``rates`` is what one of each foreign currency is worth in the base one.

    Every figure is taken to cents before it is added to another, so that each
    total is that of the figures as they are shown, on every page and in the
    history.
    """
    found = [(fund, converted(fund, rates)) for fund in funds]
    counted = [(fund.kind, made[0]) for fund, made in found if made]
    unlisted = _sum([bucket for _, bucket in counted])
    kinds = tuple(
        (kind, _sum(of_kind))
        for kind in KINDS
        if (of_kind := [bucket for k, bucket in counted if k == kind])
    )
    dated = [(f.name, f.as_of) for f in funds]
    dated += [(b.account, b.as_of) for b in balances]
    return NetWorth(
        listed=Bucket(cents(listed.cost), cents(listed.value)),
        unlisted=unlisted,
        cash=cents(cash),
        retirement=sum((cents(b.amount) for b in balances), Decimal(0)),
        left_out=tuple(fund.name for fund, made in found if not made),
        stale=tuple(name for name, as_of in dated if is_stale(as_of, today)),
        kinds=kinds,
    )
