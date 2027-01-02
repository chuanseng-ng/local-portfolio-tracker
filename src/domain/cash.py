"""The cash ledger's sums, and what a trade writes in it.

Amounts are in the base currency and positive; ``flow`` says which way they go.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import MAX_EMAX, MAX_PREC, MIN_EMIN, ROUND_HALF_UP, Context, Decimal

# The sub-flows a new or edited entry may have. Imported rows may hold others.
FLOWS: dict[str, tuple[str, ...]] = {
    "Inflow": (
        "Money Injection",
        "Proceeds from Sale",
        "Dividend Income",
        "Interest Income",
        "Business Income",
        "Capital Return",
    ),
    "Outflow": ("Money Withdrawal", "Purchase of Asset"),
}
_TRADE_FLOWS = {
    "Buy": ("Outflow", "Purchase of Asset"),
    "Sell": ("Inflow", "Proceeds from Sale"),
    "Div": ("Inflow", "Dividend Income"),
}
# Sums and products here are never rounded except where said.
_EXACT = Context(prec=MAX_PREC, Emax=MAX_EMAX, Emin=MIN_EMIN)
_CENT = Decimal("0.01")


@dataclass(frozen=True)
class CashEntry:
    id: int | None
    date: date
    flow: str
    sub_flow: str
    amount: Decimal
    related_asset: str | None = None
    conversion_ratio: Decimal | None = None
    remarks: str | None = None
    transaction_id: int | None = None  # set when a trade wrote the entry
    link_role: str | None = None  # "trade" or "injection", with transaction_id


def cents(amount: Decimal) -> Decimal:
    """To two places, half up: how an amount typed or worked out is stored."""
    return amount.quantize(_CENT, rounding=ROUND_HALF_UP, context=_EXACT)


def signed(entry: CashEntry) -> Decimal:
    return entry.amount if entry.flow == "Inflow" else entry.amount.copy_negate()


def balance(entries: Iterable[CashEntry]) -> Decimal:
    total = Decimal(0)
    for entry in entries:
        total = _EXACT.add(total, signed(entry))
    return total


def with_running(
    entries: Iterable[CashEntry], opening: Decimal = Decimal(0)
) -> list[tuple[CashEntry, Decimal]]:
    """Each entry with the total after it; ``entries`` are oldest first."""
    total = opening
    found = []
    for entry in entries:
        total = _EXACT.add(total, signed(entry))
        found.append((entry, total))
    return found


def trade_entries(
    txn_type: str,
    trade_amount: Decimal | None,
    ratio: Decimal,
    paid_with_new_money: bool,
    *,
    date: date,
    asset: str,
    transaction_id: int,
) -> list[CashEntry]:
    """What a trade writes in the ledger.

    ``trade_amount`` is the ledger's own figure for the trade in its market's
    currency, and ``ratio`` what one of that is worth in the base currency. A
    split moves no money, and nor does a trade that comes to nothing. A sale (or
    dividend) that comes to less than nothing takes money out. New money comes
    first, so that the running total never dips below where it started.
    """
    if txn_type not in _TRADE_FLOWS or trade_amount is None:
        return []
    net = cents(_EXACT.multiply(trade_amount, ratio))
    if not net:
        return []
    amount = net.copy_abs()

    def entry(
        flow: str, sub_flow: str, role: str, remarks: str | None = None
    ) -> CashEntry:
        return CashEntry(
            None,
            date,
            flow,
            sub_flow,
            amount,
            related_asset=asset,
            conversion_ratio=ratio,
            remarks=remarks,
            transaction_id=transaction_id,
            link_role=role,
        )

    if net < 0:
        return [entry("Outflow", "Money Withdrawal", "trade", "Fees above proceeds")]
    made = [entry(*_TRADE_FLOWS[txn_type], "trade")]
    if txn_type == "Buy" and paid_with_new_money:
        made.insert(0, entry("Inflow", "Money Injection", "injection"))
    return made
