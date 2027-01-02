"""The cash ledger's sums. All figures here are invented."""

from datetime import date
from decimal import Decimal

import pytest

from domain.cash import (
    FLOWS,
    CashEntry,
    balance,
    signed,
    trade_entries,
    with_running,
)

D = Decimal
DAY = date(2024, 3, 1)


def entry(amount: str, flow: str = "Inflow", number: int = 1) -> CashEntry:
    sub_flow = FLOWS[flow][0]
    return CashEntry(number, DAY, flow, sub_flow, D(amount))


def test_the_listed_pairings() -> None:
    assert FLOWS == {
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


def test_money_in_adds_and_money_out_takes_away() -> None:
    assert signed(entry("5", "Inflow")) == D("5")
    assert signed(entry("5", "Outflow")) == D("-5")


def test_a_balance_may_be_negative() -> None:
    assert balance([entry("10"), entry("25.50", "Outflow")]) == D("-15.50")
    assert balance([]) == D(0)


def test_sums_are_decimal_not_float() -> None:
    assert balance([entry("0.1"), entry("0.2")]) == D("0.3")
    assert str(balance([entry("0.10"), entry("0.20")])) == "0.30"


def test_huge_sums_are_exact() -> None:
    assert balance([entry("1e30"), entry("0.01")]) == D(
        "1000000000000000000000000000000.01"
    )


def test_running_totals_follow_the_order_given() -> None:
    entries = [entry("10", number=1), entry("30", "Outflow", 2), entry("5", number=3)]
    running = with_running(entries, opening=D("100"))
    assert [(e.id, total) for e, total in running] == [
        (1, D("110")),
        (2, D("80")),
        (3, D("85")),
    ]


def trade(
    kind: str, amount: str, ratio: str = "1", new_money: bool = False
) -> list[tuple[str, str, Decimal, str | None]]:
    made = trade_entries(
        kind,
        D(amount),
        D(ratio),
        new_money,
        date=DAY,
        asset="Orchid Bank",
        transaction_id=7,
    )
    for item in made:
        assert (item.id, item.date, item.related_asset) == (None, DAY, "Orchid Bank")
        assert item.transaction_id == 7
        assert item.conversion_ratio == D(ratio)
    return [(e.flow, e.sub_flow, e.amount, e.link_role) for e in made]


def test_a_buy_takes_cash_out() -> None:
    assert trade("Buy", "205") == [
        ("Outflow", "Purchase of Asset", D("205.00"), "trade")
    ]


def test_a_buy_with_new_money_puts_it_in_too() -> None:
    # The money goes in first, so that the total never dips.
    assert trade("Buy", "205", new_money=True) == [
        ("Inflow", "Money Injection", D("205.00"), "injection"),
        ("Outflow", "Purchase of Asset", D("205.00"), "trade"),
    ]


@pytest.mark.parametrize(
    ("kind", "sub_flow"),
    [("Sell", "Proceeds from Sale"), ("Div", "Dividend Income")],
)
def test_a_sale_and_a_dividend_bring_cash_in(kind: str, sub_flow: str) -> None:
    assert trade(kind, "205", new_money=True) == [
        ("Inflow", sub_flow, D("205.00"), "trade")
    ]


def test_a_split_moves_no_cash() -> None:
    assert (
        trade_entries(
            "Split",
            None,
            D(1),
            True,
            date=DAY,
            asset="Orchid Bank",
            transaction_id=7,
        )
        == []
    )


@pytest.mark.parametrize(
    ("amount", "ratio", "expected"),
    [
        ("10", "1.3", "13.00"),
        ("1.005", "1", "1.01"),  # half up, not to even
        ("33.33", "1.35125", "45.04"),
        ("999999999999.99999999", "999999999999.99999999", None),
    ],
)
def test_the_amount_is_converted_and_rounded_to_cents(
    amount: str, ratio: str, expected: str | None
) -> None:
    [(_, _, found, _)] = trade("Sell", amount, ratio)
    assert found.as_tuple().exponent == -2
    if expected:
        assert str(found) == expected


@pytest.mark.parametrize("amount", ["0", "0.004", "-0.004"])
def test_nothing_is_written_for_no_money(amount: str) -> None:
    # Fees that eat all the proceeds, and no more.
    assert trade("Sell", amount) == []


@pytest.mark.parametrize("kind", ["Sell", "Div"])
def test_less_than_nothing_is_money_out(kind: str) -> None:
    # An amount is always above 0; the direction says the rest.
    assert trade(kind, "-3") == [("Outflow", "Money Withdrawal", D("3.00"), "trade")]
