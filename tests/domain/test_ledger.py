"""Position maths. All ledgers here are invented."""

from datetime import date
from decimal import Decimal as D
from typing import Literal

import pytest

from domain.ledger import LedgerError, Position, Txn, apply, compute_position, value


def txn(
    kind: Literal["Buy", "Sell", "Div", "Split"],
    day: str,
    units: str = "0",
    price: str = "0",
    fees: str = "0",
    ratio: str | None = None,
    id: int | None = None,
) -> Txn:
    return Txn(
        id=id,
        date=date.fromisoformat(day),
        type=kind,
        units=D(units),
        price=D(price),
        fees=D(fees),
        split_ratio=None if ratio is None else D(ratio),
    )


def buy(
    day: str, units: str, price: str, fees: str = "0", id: int | None = None
) -> Txn:
    return txn("Buy", day, units, price, fees, id=id)


def sell(
    day: str, units: str, price: str, fees: str = "0", id: int | None = None
) -> Txn:
    return txn("Sell", day, units, price, fees, id=id)


def position(units: str, cost: str) -> Position:
    return Position(D(units), D(cost), D("0"), D("0"))


def test_buy_adds_fees_to_cost() -> None:
    p = compute_position([buy("2024-01-02", "1000", "0.715", fees="30")])
    assert (p.units, p.cost) == (D("1000"), D("745.000"))


def test_partial_sell_uses_weighted_average() -> None:
    p = Position(D("4000"), D("11634.99"), D("0"), D("0"))
    p = apply(p, sell("2024-06-01", "1000", "2.923", fees="28"))
    assert p.units == D("3000")
    assert p.cost.quantize(D("0.01")) == D("8726.24")
    assert p.realised.quantize(D("0.01")) == D("-13.75")  # 2895.00 - 2908.7475


def test_full_sell_leaves_no_cost_behind() -> None:
    p = apply(position("3", "100"), sell("2024-06-01", "3", "40"))
    assert (p.units, p.cost, p.realised) == (D("0"), D("0"), D("20"))
    assert p.avg_cost is None


def test_dividend_does_not_change_cost() -> None:
    p = apply(position("7", "100"), txn("Div", "2024-04-01", "7", "0.26"))
    assert p.dividends == D("1.82")
    assert (p.units, p.cost, p.realised) == (D("7"), D("100"), D("0"))


def test_split_multiplies_units_keeps_cost() -> None:
    p = apply(position("2", "1071"), txn("Split", "2024-05-01", ratio="4"))
    assert (p.units, p.cost) == (D("8"), D("1071"))
    assert p.avg_cost == D("133.875")


@pytest.mark.parametrize("ratio", [None, "0", "-2"])
def test_split_without_a_positive_ratio_raises(ratio: str | None) -> None:
    with pytest.raises(LedgerError, match="Split ratio must be more than 0"):
        apply(position("2", "10"), txn("Split", "2024-05-01", ratio=ratio))


def test_split_rounds_units_to_8_places_so_they_can_all_be_sold() -> None:
    history = [
        buy("2024-01-02", "13.9951", "10"),
        txn("Split", "2024-02-01", ratio="0.33333333"),
    ]
    held = compute_position(history).units
    assert held == held.quantize(D("0.00000001"))
    p = compute_position([*history, sell("2024-03-01", str(held), "31")])
    assert (p.units, p.cost) == (D("0"), D("0"))


def test_split_by_a_third_gives_whole_units() -> None:
    history = [
        buy("2024-01-02", "30000", "1"),
        txn("Split", "2024-02-01", ratio=str(D(1) / D(3))),
    ]
    assert compute_position(history).units == D("10000")
    p = compute_position([*history, sell("2024-03-01", "10000", "3")])
    assert (p.units, p.cost) == (D("0"), D("0"))


def test_huge_split_does_not_overflow() -> None:
    p = apply(
        position("999999999999", "1"),
        txn("Split", "2024-05-01", ratio="999999999999"),
    )
    assert p.units == D("999999999999") * D("999999999999")


def test_fractional_units() -> None:
    p = compute_position(
        [buy("2024-01-02", "13.9951", "71.45"), sell("2024-02-02", "0.0001", "72")]
    )
    assert p.units == D("13.9950")


def test_sell_more_than_held_raises() -> None:
    history = [buy("2024-01-02", "3", "10"), sell("2024-03-01", "5", "11")]
    with pytest.raises(LedgerError) as caught:
        compute_position(history)
    assert caught.value.message == "Cannot sell 5 units: only 3 held on 1 Mar 2024"
    assert str(caught.value) == caught.value.message
    assert caught.value.txn_index == 1


def test_validate_rejects_history_that_oversells() -> None:
    early_buy = buy("2024-01-02", "10", "1", id=1)
    later = [buy("2024-02-02", "5", "1", id=2), sell("2024-03-01", "12", "2", id=3)]
    assert compute_position([early_buy, *later]).units == D("3")
    # Newest first: the index points into the list as given, not as sorted.
    with pytest.raises(LedgerError) as caught:
        compute_position(later[::-1])
    assert caught.value.txn_index == 0


def test_rebuy_after_full_exit_restarts_average_cost() -> None:
    p = compute_position(
        [
            buy("2023-01-02", "10", "5"),
            txn("Div", "2023-06-01", "10", "0.1"),
            sell("2023-07-01", "10", "8"),
            buy("2024-01-02", "4", "20", fees="2"),
        ]
    )
    assert p.avg_cost == D("20.5")
    assert (p.realised, p.dividends) == (D("30"), D("1.0"))


def test_same_day_orders_by_id() -> None:
    first = buy("2024-01-02", "5", "1", id=1)
    second = sell("2024-01-02", "5", "2", id=2)
    assert compute_position([second, first]).units == D("0")
    with pytest.raises(LedgerError):
        compute_position(
            [buy("2024-01-02", "5", "1", id=2), sell("2024-01-02", "5", "2", id=1)]
        )


def test_unsaved_transaction_goes_last_on_its_day() -> None:
    history = [sell("2024-01-02", "5", "2"), buy("2024-01-02", "5", "1", id=7)]
    assert compute_position(history).units == D("0")


def test_position_without_price_has_no_value() -> None:
    v = value(Position(D("10"), D("100"), D("0"), D("0")), None, None, None)
    assert v.market_value is None
    assert v.unrealised is None
    assert v.unrealised_pct is None
    assert v.price_source is None
    assert v.last_price is None
    assert v.expected_annual_dividends == D("0")
    assert v.yield_on_cost == D("0")


def test_manual_price_wins_over_feed() -> None:
    v = value(position("10", "100"), D("12"), D("11"), D("0.5"))
    assert (v.last_price, v.price_source) == (D("12"), "manual")
    assert (v.market_value, v.unrealised) == (D("120"), D("20"))
    assert v.unrealised_pct == D("0.2")
    assert (v.expected_annual_dividends, v.yield_on_cost) == (D("5.0"), D("0.05"))


def test_feed_price_used_without_manual() -> None:
    v = value(position("10", "100"), None, D("9"), None)
    assert (v.last_price, v.price_source, v.unrealised) == (D("9"), "feed", D("-10"))


def test_unrealised_pct_none_when_cost_zero() -> None:
    v = value(position("10", "0"), None, D("3"), D("1"))
    assert v.unrealised == D("30")
    assert v.unrealised_pct is None
    assert v.yield_on_cost is None
