"""What the server gives the chart readout: every plotted day, already written
as the page writes money. All figures invented."""

import re
from datetime import date, timedelta

import pytest
from flask.testing import FlaskClient
from tests.routes.conftest import Portfolio
from tests.routes.test_history_routes import on, page, row, words
from tests.routes.test_history_scope import holdings_only
from tests.routes.test_summary_history_chart import block, points, summary


@pytest.fixture(autouse=True)
def pinned_today(monkeypatch: pytest.MonkeyPatch) -> None:
    on(monkeypatch, "2027-01-02")
    monkeypatch.setattr("routes.summary_routes.today", lambda: date(2027, 1, 2))


def days(html: str) -> list[str]:
    """Each plotted day of the readout's list, as it reads."""
    found = re.findall(r'<ol class="chart-days" hidden>(.*?)</ol>', html, re.S)
    assert len(found) == 1, "one list for one chart"
    return [words(item) for item in re.findall(r"<li>(.*?)</li>", found[0], re.S)]


def test_every_plotted_day_is_given_with_its_figures(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    row(portfolio, "2026-03-01", "900", "1000")
    row(portfolio, "2026-07-01", "1000", "1000")
    row(portfolio, "2027-01-02", "1500.5", "1200")
    html = page(auth_client)
    assert days(html) == [
        "1 Mar 2026 Value S$ 900.00 Cost S$ 1,000.00 Gain ▼ −S$ 100.00 −10.00%",
        "1 Jul 2026 Value S$ 1,000.00 Cost S$ 1,000.00 Gain S$ 0.00 0.00%",
        "2 Jan 2027 Value S$ 1,500.50 Cost S$ 1,200.00 Gain ▲ +S$ 300.50 +25.04%",
    ]
    # Money goes through money(), so that "Hide" masks it.
    assert html.count('<span class="amount-value">S$ 1,500.50</span>') >= 2
    assert re.search(r'class="chart-readout" data-chart-readout hidden', html)
    assert "js/chart_readout.js" in html
    assert " style=" not in html


def test_rows_left_off_the_chart_are_left_out_of_the_readout(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    holdings_only(portfolio, "2026-03-01", "2026-04-01")
    row(portfolio, "2026-12-01", "900", "800")
    row(portfolio, "2027-01-02", "950", "800")
    found = days(page(auth_client))
    assert [line.split(" Value")[0] for line in found] == ["1 Dec 2026", "2 Jan 2027"]


def test_where_only_holdings_are_drawn_each_day_says_so(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    holdings_only(portfolio, "2026-12-01", "2027-01-02")
    found = days(page(auth_client))
    assert all(" holdings only Value " in line for line in found), found


def test_a_day_with_no_row_is_not_made_up(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    for when in ("2026-12-29", "2027-01-02"):
        row(portfolio, when, "900", "800")
    found = days(page(auth_client))
    assert [line.split(" Value")[0] for line in found] == ["29 Dec 2026", "2 Jan 2027"]


@pytest.mark.parametrize("rows", [[], ["2027-01-02"], ["2024-01-01", "2027-01-02"]])
def test_without_a_chart_there_is_no_readout(
    auth_client: FlaskClient, portfolio: Portfolio, rows: list[str]
) -> None:
    for when in rows:
        row(portfolio, when, "900", "800")
    html = page(auth_client)
    for absent in ("chart-readout", "chart-days", "chart_readout.js"):
        assert absent not in html, absent


def daily(portfolio: Portfolio, count: int) -> None:
    last = date(2027, 1, 2)
    for n in range(count):
        when = last - timedelta(days=count - 1 - n)
        row(portfolio, when, str(1000 + n % 37), "1000")


LONG = "This range is long"


@pytest.mark.parametrize(("count", "query"), [(366, ""), (800, "?range=all")])
def test_every_row_of_a_range_of_up_to_800_is_drawn_and_read(
    auth_client: FlaskClient, portfolio: Portfolio, count: int, query: str
) -> None:
    daily(portfolio, count)
    html = page(auth_client, query)
    assert len(days(html)) == len(points(html, "chart-value")) == count
    assert len(points(html, "chart-cost")) == count
    assert LONG not in html


def test_a_longer_range_is_sampled_and_says_so(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    daily(portfolio, 900)
    html = page(auth_client, "?range=all")
    drawn = len(points(html, "chart-value"))
    assert len(days(html)) == drawn <= 800
    assert (
        f"This range is long, so the chart shows {drawn} of its 900 days; "
        "the table below has them all." in words(html)
    )
    # A shorter range of the same rows is whole, and says nothing of it.
    assert LONG not in page(auth_client, "?range=1y")


def test_the_summary_draws_every_day_of_its_year(
    auth_client: FlaskClient, two_markets: Portfolio
) -> None:
    daily(two_markets, 900)
    html = summary(auth_client)
    assert len(days(html)) == len(points(html, "chart-value")) == 366
    assert LONG not in html


def test_the_summary_gives_its_days_outside_the_link(
    auth_client: FlaskClient, two_markets: Portfolio
) -> None:
    row(two_markets, "2026-07-01", "900", "1000")
    row(two_markets, "2027-01-02", "1200", "1000")
    html = summary(auth_client)
    assert days(html) == [
        "1 Jul 2026 Value S$ 900.00 Cost S$ 1,000.00 Gain ▼ −S$ 100.00 −10.00%",
        "2 Jan 2027 Value S$ 1,200.00 Cost S$ 1,000.00 Gain ▲ +S$ 200.00 +20.00%",
    ]
    # The link is as it was: named by its caption, with no amounts in it.
    assert "S$" not in block(html)
    assert "chart-readout" not in block(html)
    assert "js/chart_readout.js" in html


def test_the_summary_without_a_chart_has_no_readout(
    auth_client: FlaskClient, two_markets: Portfolio
) -> None:
    row(two_markets, "2027-01-02", "900", "800")
    html = summary(auth_client)
    assert "chart-readout" not in html
    assert "chart_readout.js" not in html
