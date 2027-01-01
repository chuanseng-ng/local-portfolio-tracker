"""Bucket totals. All figures here are invented."""

from decimal import Decimal as D

from domain.ledger import Position, Valuation, value
from domain.summary import Bucket, bucket_for_market, totals


def valuation(
    units: str,
    cost: str,
    price: str | None,
    realised: str = "0",
    dividends: str = "0",
    per_unit: str | None = None,
) -> Valuation:
    return value(
        Position(D(units), D(cost), D(realised), D(dividends)),
        None,
        None if price is None else D(price),
        None if per_unit is None else D(per_unit),
    )


def test_bucket_converts_with_rate() -> None:
    bucket = bucket_for_market(
        "USD securities",
        "USD",
        [
            valuation("10", "80", "10", realised="5", dividends="2", per_unit="1"),
            # No price: left out of cost, value and unrealised.
            valuation("3", "50", None, realised="1", dividends="4"),
            # Closed and unpriced: nothing is missing from the totals.
            valuation("0", "0", None, realised="7"),
        ],
        D("1.30"),
    )
    assert bucket == Bucket(
        label="USD securities",
        market_code="USD",
        cost=D("104.00"),
        value=D("130.00"),
        unrealised=D("26.00"),
        realised=D("16.90"),
        dividends=D("7.80"),
        expected_annual_dividends=D("13.00"),
        unpriced_count=1,
    )


def test_unpriced_holding_adds_no_expected_dividends() -> None:
    bucket = bucket_for_market(
        "SGD securities",
        "SGD",
        [
            valuation("10", "1000", "100", per_unit="4"),
            valuation("90", "9000", None, realised="3", dividends="5", per_unit="5"),
        ],
        D("1"),
    )
    assert bucket.expected_annual_dividends == D("40")
    assert (bucket.cost, bucket.realised, bucket.dividends) == (D("1000"), D(3), D(5))
    assert bucket.unpriced_count == 1


def test_empty_bucket_is_all_zero() -> None:
    bucket = bucket_for_market("TWD securities", "TWD", [], D("0.04"))
    assert (bucket.cost, bucket.value, bucket.unpriced_count) == (D("0"), D("0"), 0)


def test_totals_sum_buckets() -> None:
    first = bucket_for_market(
        "SGD",
        "SGD",
        [valuation("1", "10", "12", realised="1", dividends="2", per_unit="3")],
        D("1"),
    )
    second = bucket_for_market(
        "USD",
        "USD",
        [valuation("1", "20", "15", realised="4"), valuation("1", "9", None)],
        D("2"),
    )
    assert totals([first, second]) == Bucket(
        label="Total",
        market_code="",
        cost=D("50"),
        value=D("42"),
        unrealised=D("-8"),
        realised=D("9"),
        dividends=D("2"),
        expected_annual_dividends=D("3"),
        unpriced_count=1,
    )


def test_totals_of_nothing() -> None:
    assert totals([]).value == D("0")
