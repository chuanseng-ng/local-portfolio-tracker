"""Dividends and realised gains by year. All figures invented and worked by hand."""

from collections.abc import Mapping, Sequence
from datetime import date, timedelta
from decimal import Decimal
from typing import Literal

from domain import yearly
from domain.conversion import RateBook
from domain.ledger import Txn

D = Decimal
MARKETS = ("SGD", "USD", "TWD")
RATES = {"SGD": D(1), "USD": D("1.30")}
# A rate for every week, so that each day has its own.
WEEKS = [date(2023, 1, 2) + timedelta(weeks=n) for n in range(300)]


def report(
    instruments: Sequence[tuple[str, Sequence[Txn]]],
    rates: Mapping[str, Decimal],
    markets: Sequence[str],
) -> yearly.Report:
    """Each market's code is its currency here, at one rate throughout."""
    book = RateBook({m: [(day, rate) for day in WEEKS] for m, rate in rates.items()})
    return yearly.report(instruments, {m: m for m in markets}, book, markets)


def test_each_sale_and_dividend_is_converted_at_its_own_day() -> None:
    book = RateBook(
        {"USD": [(date(2025, 4, 1), D("1.40")), (date(2025, 5, 1), D("1.35"))]}
    )
    history = [*COBALT, txn("Div", "2025-08-01", "0", "0")]
    found = yearly.report([("USD", history)], {"USD": "USD"}, book, MARKETS)
    (year,) = found.years
    # 15 × 1.40 and 50 × 1.35; the last, of nothing, has no rate of its day.
    assert (year.dividends, year.realised) == (D("21.00"), D("67.50"))
    assert (found.dividends, found.realised) == (D("21.00"), D("67.50"))
    assert (year.at_latest, found.at_latest, found.fallback) == (1, 1, ["USD"])
    assert year.lines[0].dividends == yearly.Figure(D(15), D("21.00"), 1)


def txn(
    kind: Literal["Buy", "Sell", "Div", "Split"],
    day: str,
    units: str = "0",
    price: str = "0",
    fees: str = "0",
    ratio: str | None = None,
) -> Txn:
    return Txn(
        None,
        date.fromisoformat(day),
        kind,
        D(units),
        D(price),
        D(fees),
        None if ratio is None else D(ratio),
    )


# Cost 1005; the sale of 40 removes 402 for 475: a gain of 73. The split leaves
# 120 units costing 603; selling half for 240 removes 301.50: a loss of 61.50.
ORCHID = [
    txn("Buy", "2024-01-02", "100", "10", "5"),
    txn("Div", "2024-06-01", "100", "0.5"),
    txn("Sell", "2025-03-01", "40", "12", "5"),
    txn("Split", "2025-04-01", ratio="2"),
    txn("Sell", "2026-02-01", "60", "4"),
]
COBALT = [  # US$: a gain of 50 and dividends of 15 in 2025
    txn("Buy", "2024-03-01", "10", "20"),
    txn("Div", "2025-04-01", "10", "1.5"),
    txn("Sell", "2025-05-01", "10", "25"),
]
EXPIRED = [  # US$ 60 written off in 2026 by a sale at nothing
    txn("Buy", "2025-07-01", "2", "30"),
    txn("Sell", "2026-07-01", "2", "0"),
]
MIXED = [("SGD", ORCHID), ("USD", COBALT), ("USD", EXPIRED)]


def test_each_year_has_its_sales_and_dividends_newest_first() -> None:
    found = report(MIXED, RATES, MARKETS)
    assert [(y.year, y.dividends, y.realised) for y in found.years] == [
        (2026, D("0.00"), D("-139.50")),  # -61.50 and US$ -60 at 1.30
        (2025, D("19.50"), D("138.00")),  # 73 and US$ 50 at 1.30
        (2024, D("50.00"), D("0.00")),
    ]
    assert (found.dividends, found.realised) == (D("69.50"), D("-1.50"))
    assert found.left_out == []


def test_a_market_has_its_own_amount_beside_the_base_one() -> None:
    year = report(MIXED, RATES, MARKETS).years[1]
    assert year.year == 2025
    assert year.lines == [
        yearly.Line("SGD", None, yearly.Figure(D(73), D("73.00"))),
        yearly.Line(
            "USD",
            yearly.Figure(D(15), D("19.50")),
            yearly.Figure(D(50), D("65.00")),
        ),
    ]


def test_buys_and_splits_alone_make_no_year() -> None:
    quiet = [txn("Buy", "2020-01-02", "1", "1"), txn("Split", "2021-01-02", ratio="3")]
    assert report([("SGD", quiet)], RATES, MARKETS).years == []
    assert report([], RATES, MARKETS).years == []


def test_a_split_makes_no_gain() -> None:
    split = [
        txn("Buy", "2024-01-02", "10", "10"),
        txn("Split", "2025-01-02", ratio="4"),
        txn("Sell", "2025-02-02", "40", "2.5"),
    ]
    (year,) = report([("SGD", split)], RATES, MARKETS).years
    assert year.realised == D("0.00")
    assert year.realised_bar == "0.00%"


def test_a_market_without_a_rate_is_left_out_and_named() -> None:
    lantern = [
        txn("Buy", "2025-01-02", "10", "100"),
        txn("Div", "2025-08-01", "10", "3"),
        txn("Sell", "2027-01-02", "10", "90"),
    ]
    found = report([("TWD", lantern), ("SGD", ORCHID)], RATES, MARKETS)
    assert found.left_out == ["TWD"]
    by_year = {y.year: y for y in found.years}
    # Nothing but TWD: there is no total to give.
    assert (by_year[2027].realised, by_year[2027].dividends) == (None, D("0.00"))
    # TWD dividends beside an SGD sale.
    assert (by_year[2025].dividends, by_year[2025].realised) == (None, D("73.00"))
    assert by_year[2025].left_out == ["TWD"]
    assert by_year[2025].lines[1] == yearly.Line(
        "TWD", yearly.Figure(D(30), None), None
    )
    assert (found.dividends, found.realised) == (D("50.00"), D("11.50"))


def test_each_figure_is_rounded_on_its_own() -> None:
    """S$ 4.404 a year is S$ 4.40 in both years, as the other pages have it,
    though the two make S$ 8.81."""
    twice = [
        txn("Div", "2025-05-01", "120", "0.0367"),
        txn("Div", "2026-05-01", "120", "0.0367"),
    ]
    found = report([("SGD", twice)], RATES, MARKETS)
    assert [y.dividends for y in found.years] == [D("4.40"), D("4.40")]
    for year in found.years:
        assert year.lines[0].dividends
        assert year.lines[0].dividends.base == D("4.40")
    assert found.dividends == D("8.81")


def test_a_year_is_rounded_from_its_exact_sum_not_from_its_cells() -> None:
    drip = [txn("Div", "2025-05-01", "1", "0.004")]
    one_to_one = {"SGD": D(1), "USD": D(1)}
    found = report([("SGD", drip), ("USD", drip)], one_to_one, MARKETS)
    (year,) = found.years
    assert [line.dividends.base for line in year.lines if line.dividends] == [
        D("0.00"),
        D("0.00"),
    ]
    assert (year.dividends, found.dividends) == (D("0.01"), D("0.01"))


def test_a_loss_is_below_nothing_in_its_cell_its_year_and_in_all() -> None:
    sunk = [
        txn("Buy", "2024-01-02", "20", "10"),
        txn("Sell", "2025-02-01", "10", "4.123"),  # a loss of 58.77
        txn("Sell", "2026-02-01", "10", "11"),  # a gain of 10
    ]
    found = report([("SGD", sunk)], RATES, MARKETS)
    gain, loss = found.years
    assert loss.lines[0].realised == yearly.Figure(D("-58.770"), D("-58.77"))
    assert (gain.realised, loss.realised) == (D("10.00"), D("-58.77"))
    assert found.realised == D("-48.77")
    assert (gain.realised_bar, loss.realised_bar) == ("17.02%", "100.00%")


def test_what_is_left_out_is_named_for_each_kind() -> None:
    cobalt = [txn("Div", "2025-05-01", "1", "2")]
    lantern = [
        txn("Buy", "2025-01-02", "1", "10"),
        txn("Sell", "2025-08-01", "1", "12"),
    ]
    found = report(
        [("SGD", ORCHID), ("USD", cobalt), ("TWD", lantern)], {"SGD": D(1)}, MARKETS
    )
    year = found.years[1]
    assert (year.dividends_left_out, year.realised_left_out) == (["USD"], ["TWD"])
    assert (found.dividends_left_out, found.realised_left_out) == (["USD"], ["TWD"])
    # SGD dividends of 2024 are still counted.
    assert found.dividends == D("50.00")

    alone = report([("USD", cobalt)], {}, MARKETS)
    # Nothing of the kind has a rate: no total, rather than S$ 0.00.
    assert (alone.dividends, alone.realised) == (None, D("0.00"))


def test_every_bar_is_on_one_scale_across_years() -> None:
    found = report(MIXED, RATES, MARKETS)
    # The largest figure is the S$ 139.50 loss of 2026.
    assert [(y.dividends_bar, y.realised_bar) for y in found.years] == [
        ("0.00%", "100.00%"),
        ("13.98%", "98.92%"),
        ("35.84%", "0.00%"),
    ]


def test_a_tiny_figure_still_shows() -> None:
    pairs = [
        txn("Div", "2024-05-01", "1", "1000000"),
        txn("Div", "2025-05-01", "1", "1"),
    ]
    found = report([("SGD", pairs)], RATES, MARKETS)
    assert found.years[0].dividends_bar == "0.50%"
