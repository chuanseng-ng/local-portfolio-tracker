"""The totals beyond the listed holdings, worked out by hand. Figures invented."""

from datetime import date, timedelta
from decimal import Decimal

from domain.net_worth import Bucket, NetWorth, is_stale, net_worth
from repository.other_assets import RetirementBalance, UnlistedFund

D = Decimal
TODAY = date(2027, 1, 2)
LISTED = Bucket(cost=D("1000"), value=D("1200"))
NOTHING = Bucket(cost=D(0), value=D(0))


def fund(
    name: str, cost: str, value: str, currency: str = "SGD", age: int = 0
) -> UnlistedFund:
    as_of = TODAY - timedelta(days=age)
    return UnlistedFund(None, name, currency, D(cost), D(value), None, as_of)


def balance(account: str, amount: str, age: int = 0) -> RetirementBalance:
    return RetirementBalance(
        None, account, D(amount), None, TODAY - timedelta(days=age)
    )


def test_every_total_by_hand() -> None:
    found = net_worth(
        LISTED,
        [
            fund("Harbour Growth Fund", "500", "650"),
            fund("Lantern Income Plan", "100", "90"),
        ],
        [balance("Ordinary", "3000"), balance("SRS", "700.50")],
        D("250.25"),
        {},
        TODAY,
    )
    assert found.listed == LISTED
    assert found.unlisted == Bucket(cost=D("600"), value=D("740"))
    assert found.cash == D("250.25")
    assert found.retirement == D("3700.50")
    assert found.invested_cost == D("1850.25")  # 1000 + 600 + 250.25
    assert found.invested_value == D("2190.25")  # 1200 + 740 + 250.25
    assert found.with_retirement == D("5890.75")  # 2190.25 + 3700.50
    assert (found.left_out, found.stale) == ((), ())


def test_a_foreign_fund_is_converted_to_cents() -> None:
    found = net_worth(
        NOTHING,
        [fund("Maple Note", "100.01", "200.01", "USD")],
        [],
        D(0),
        {"USD": D("1.35")},
        TODAY,
    )
    # 100.01 x 1.35 = 135.0135 and 200.01 x 1.35 = 270.0135, half up to cents.
    assert found.unlisted == Bucket(cost=D("135.01"), value=D("270.01"))


def test_a_fund_without_a_rate_is_left_out_and_named() -> None:
    found = net_worth(
        LISTED,
        [
            fund("Maple Note", "100", "200", "USD"),
            fund("Harbour Growth Fund", "1", "2"),
        ],
        [],
        D(0),
        {},
        TODAY,
    )
    assert found.unlisted == Bucket(cost=D(1), value=D(2))
    assert found.left_out == ("Maple Note",)
    assert found.invested_value == D(1202)


def test_stale_at_91_days_and_not_at_90() -> None:
    assert not is_stale(TODAY - timedelta(days=90), TODAY)
    assert is_stale(TODAY - timedelta(days=91), TODAY)
    found = net_worth(
        NOTHING,
        [fund("Old Fund", "1", "2", age=91), fund("New Fund", "1", "2", age=90)],
        [balance("Special", "5", age=91), balance("SRS", "5", age=90)],
        D(0),
        {},
        TODAY,
    )
    assert found.stale == ("Old Fund", "Special")
    # A stale figure still counts.
    assert found.unlisted.value == D(4)
    assert found.retirement == D(10)


def test_empty_sections() -> None:
    found = net_worth(NOTHING, [], [], D(0), {}, TODAY)
    assert found == NetWorth(NOTHING, NOTHING, D(0), D(0), (), ())
    assert found.invested_cost == found.invested_value == D(0)
    assert found.with_retirement == D(0)


def test_every_figure_is_rounded_before_it_is_added() -> None:
    found = net_worth(
        Bucket(cost=D("10.004"), value=D("10.005")),
        [fund("A", "1.005", "1.005"), fund("B", "1.005", "1.005")],
        [balance("Ordinary", "1.005"), balance("SRS", "1.005")],
        D("1.004"),
        {},
        TODAY,
    )
    assert found.listed == Bucket(cost=D("10.00"), value=D("10.01"))
    assert found.unlisted == Bucket(cost=D("2.02"), value=D("2.02"))
    assert found.cash == D("1.00")
    assert found.retirement == D("2.02")
    assert found.invested_value == D("13.03")


def test_overdrawn_cash_takes_away() -> None:
    found = net_worth(LISTED, [], [balance("SRS", "10")], D("-1500"), {}, TODAY)
    assert found.invested_value == D("-300")
    assert found.with_retirement == D("-290")
