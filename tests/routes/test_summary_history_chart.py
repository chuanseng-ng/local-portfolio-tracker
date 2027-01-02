"""The small value-versus-cost chart on the summary. All figures invented."""

import re
from collections.abc import Callable
from datetime import date, timedelta
from decimal import Decimal

import pytest
from flask.testing import FlaskClient
from tests.routes.conftest import Portfolio
from tests.routes.test_history_routes import row, words

from domain.cash import CashEntry
from domain.history import SMALL_SAMPLE_LIMIT
from repository import cash_entries, other_assets, snapshots
from repository.other_assets import UnlistedFund

LAST = date(2027, 1, 2)


@pytest.fixture(autouse=True)
def now(monkeypatch: pytest.MonkeyPatch) -> Callable[[date], None]:
    """The summary's today, held at the latest row's day unless a test moves it."""

    def move_to(day: date) -> None:
        monkeypatch.setattr("routes.summary_routes.today", lambda: day)

    move_to(LAST)
    return move_to


def summary(client: FlaskClient) -> str:
    response = client.get("/")
    assert response.status_code == 200
    return response.get_data(as_text=True)


def block(html: str) -> str:
    found = re.findall(r'<a class="part summary-chart".*?</a>', html, re.S)
    assert len(found) == 1, "one chart, one link"
    return str(found[0])


def points(html: str, line: str) -> list[str]:
    found = re.search(rf'<polyline class="{line}" points="([^"]*)"', html)
    assert found, line
    return found[1].split()


def daily(portfolio: Portfolio, days: int) -> None:
    for n in range(days):
        value = str(1000 + n % 37)
        row(portfolio, LAST - timedelta(days=days - 1 - n), value, "1000")


def test_the_chart_links_to_history_and_is_named_by_its_caption(
    auth_client: FlaskClient, two_markets: Portfolio
) -> None:
    row(two_markets, "2026-01-02", "900", "1000")
    row(two_markets, LAST, "1200", "1000")
    html = summary(auth_client)
    found = block(html)
    assert 'href="/history"' in found
    # The drawing and the dates are left out of the name; the caption is it.
    assert re.search(r'<svg class="chart-plot"[^>]*aria-hidden="true"', found)
    assert re.search(r'class="chart-dates" aria-hidden="true"', found)
    named = re.sub(r'<(svg|span class="chart-dates").*?</\1>', "", found, flags=re.S)
    named = re.sub(r'<div class="chart-dates".*?</div>', "", named, flags=re.S)
    assert words(named).endswith(
        "Value (solid) and cost (dashed) over the last 12 months. "
        "Shown from 2 Jan 2026 to 2 Jan 2027. Open history."
    )
    # A reader of the screen has the dates already, above the caption.
    assert '<span class="visually-hidden">Shown from 2 Jan 2026' in found
    assert "aria-label" not in found
    assert "S$" not in found
    for there in ("2 Jan 2026", "2 Jan 2027", '"chart-gain"', '"chart-loss"'):
        assert there in found, there
    for refused in (" style=", "data:"):
        assert refused not in found, refused
    # After the income lines.
    assert html.index("Yield on cost") < html.index('class="part summary-chart"')


def test_a_shorter_history_says_where_it_starts(
    auth_client: FlaskClient, two_markets: Portfolio
) -> None:
    row(two_markets, "2026-12-01", "900", "800")
    row(two_markets, LAST, "900", "800")
    text = words(block(summary(auth_client)))
    assert (
        "Value (solid) and cost (dashed) since 1 Dec 2026. "
        "Shown from 1 Dec 2026 to 2 Jan 2027. Open history."
    ) in text
    assert "12 months" not in text


@pytest.mark.parametrize("before", ["2025-12-20", "2026-01-01"])
def test_a_gap_at_the_start_of_the_year_is_not_called_12_months(
    auth_client: FlaskClient, two_markets: Portfolio, before: str
) -> None:
    for when in (before, "2026-12-28", "2027-01-02"):
        row(two_markets, when, "900", "800")
    text = words(block(summary(auth_client)))
    assert "(dashed) since 28 Dec 2026." in text
    assert "12 months" not in text


@pytest.mark.parametrize(
    ("first", "caption"),
    [
        ("2023-10-14", "in the 12 months to 13 Oct 2024."),
        ("2024-03-01", "from 1 Mar 2024 to 13 Oct 2024."),
    ],
)
def test_an_old_history_is_not_said_to_reach_today(
    auth_client: FlaskClient, two_markets: Portfolio, first: str, caption: str
) -> None:
    row(two_markets, first, "900", "800")
    row(two_markets, "2024-10-13", "900", "800")
    text = words(block(summary(auth_client)))
    assert f"Value (solid) and cost (dashed) {caption} Shown from " in text
    assert "last 12 months" not in text
    assert "since" not in text


@pytest.mark.parametrize(("days_on", "current"), [(7, True), (8, False)])
def test_the_latest_row_is_old_after_a_week(
    auth_client: FlaskClient,
    two_markets: Portfolio,
    now: Callable[[date], None],
    days_on: int,
    current: bool,
) -> None:
    row(two_markets, "2026-01-02", "900", "800")
    row(two_markets, LAST, "900", "800")
    now(LAST + timedelta(days=days_on))
    text = words(block(summary(auth_client)))
    assert ("over the last 12 months." in text) is current
    assert ("in the 12 months to 2 Jan 2027." in text) is not current


@pytest.mark.parametrize(
    ("latest", "year_before", "shown"),
    [
        # 29 Feb has no day a year before: the year begins on the 28th, which
        # SQLite's '-12 months' (1 Mar) would leave out.
        (date(2028, 2, 29), date(2027, 2, 28), "28 Feb 2027"),
        (date(2027, 3, 31), date(2026, 3, 31), "31 Mar 2026"),
        (date(2027, 2, 28), date(2026, 2, 28), "28 Feb 2026"),
    ],
)
def test_the_row_twelve_months_back_is_drawn(
    auth_client: FlaskClient,
    two_markets: Portfolio,
    now: Callable[[date], None],
    latest: date,
    year_before: date,
    shown: str,
) -> None:
    for day in (year_before, latest - timedelta(days=100), latest):
        row(two_markets, day, "900", "800")
    now(latest)
    found = block(summary(auth_client))
    assert len(points(found, "chart-value")) == 3
    assert shown in found


def test_no_more_than_120_points_are_drawn(
    auth_client: FlaskClient, two_markets: Portfolio
) -> None:
    # Fewer days than a cap of twice the size would let through untouched.
    daily(two_markets, 200)
    found = block(summary(auth_client))
    for line in ("chart-value", "chart-cost"):
        assert len(points(found, line)) <= 120, line


def test_it_shows_with_other_assets_and_neither_cash_nor_holdings(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    other_assets.add_fund(
        portfolio.conn,
        UnlistedFund(
            None, "Invented Fund", "SGD", Decimal(500), Decimal(600), None, LAST
        ),
    )
    row(portfolio, "2027-01-01", "500", "600")
    row(portfolio, LAST, "500", "600")
    html = summary(auth_client)
    assert "You have no holdings yet." in html
    assert "Everything together" in html
    assert 'href="/history"' in block(html)


@pytest.mark.parametrize("days", [[], [LAST], [date(2024, 1, 1), LAST]])
def test_there_is_no_chart_without_two_days_in_the_year(
    auth_client: FlaskClient, two_markets: Portfolio, days: list[date]
) -> None:
    for day in days:
        row(two_markets, day, "900", "800")
    assert "summary-chart" not in summary(auth_client)


def test_only_the_year_to_the_latest_row_is_drawn(
    auth_client: FlaskClient, two_markets: Portfolio
) -> None:
    for when in ("2025-03-01", "2026-01-01", "2026-01-02", "2026-07-03"):
        row(two_markets, when, "900", "800")
    row(two_markets, LAST, "900", "800")
    found = block(summary(auth_client))
    assert len(points(found, "chart-value")) == 3
    assert "2 Jan 2026" in found
    assert "2025" not in found
    assert "over the last 12 months" in words(found)


def test_a_year_of_days_is_sampled_smaller_than_history(
    auth_client: FlaskClient, two_markets: Portfolio
) -> None:
    daily(two_markets, 400)
    found = block(summary(auth_client))
    assert 2 < len(points(found, "chart-cost")) <= SMALL_SAMPLE_LIMIT < 240
    assert len(found) < 8000


def test_it_shows_with_cash_and_no_holdings(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    cash_entries.add(
        portfolio.conn,
        CashEntry(None, LAST, "Inflow", "Money Injection", Decimal("500")),
    )
    row(portfolio, "2027-01-01", "500", "500")
    row(portfolio, LAST, "500", "500")
    html = summary(auth_client)
    assert "You have no holdings yet." in html
    assert 'href="/history"' in block(html)


def test_only_the_last_year_is_read(portfolio: Portfolio) -> None:
    for when in ("2020-01-01", "2025-11-01", "2026-02-01"):
        row(portfolio, when, "900", "800")
    row(portfolio, LAST, "900", "800")
    asked: list[str] = []
    portfolio.conn.set_trace_callback(asked.append)
    found = snapshots.recent(portfolio.conn)
    portfolio.conn.set_trace_callback(None)
    assert len(asked) == 1
    assert [d.date for d in found] == [date(2026, 2, 1), LAST]
    assert found[0].value == Decimal("900")


def test_there_are_no_recent_rows_in_an_empty_history(portfolio: Portfolio) -> None:
    assert snapshots.recent(portfolio.conn) == []
