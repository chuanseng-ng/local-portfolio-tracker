"""The history page. All figures invented."""

import re
from datetime import date, timedelta
from decimal import Decimal

import pytest
from flask.testing import FlaskClient
from tests.routes.conftest import Portfolio
from tests.routes.test_summary_routes import statement, visible_text

from repository import snapshots

D = Decimal


def row(
    portfolio: Portfolio,
    when: str | date,
    value: str,
    cost: str,
    collected: str = "0",
) -> None:
    day = when if isinstance(when, date) else date.fromisoformat(when)
    zero = D(0)
    snapshots.save(
        portfolio.conn,
        day,
        cost=D(cost),
        value=D(value),
        cash=zero,
        unrealised=D(value) - D(cost),
        realised=zero,
        dividends_collected=D(collected),
        expected_annual_dividends=zero,
    )
    portfolio.conn.commit()


def words(html: str) -> str:
    """As it reads: tags go without leaving a space before the punctuation."""
    return " ".join(re.sub(r"<[^>]+>", "", html).split())


def page(client: FlaskClient, query: str = "") -> str:
    response = client.get(f"/history{query}")
    assert response.status_code == 200
    return response.get_data(as_text=True)


@pytest.fixture
def three_rows(portfolio: Portfolio) -> Portfolio:
    row(portfolio, "2025-06-01", "900", "800", "10")
    row(portfolio, "2026-03-01", "1000", "1000", "30")
    row(portfolio, "2027-01-02", "1500", "1200", "55")
    return portfolio


def test_it_needs_a_login(client: FlaskClient) -> None:
    response = client.get("/history")
    assert response.status_code == 302
    assert "/login" in response.headers["Location"]


def test_with_no_rows_it_says_how_they_come(auth_client: FlaskClient) -> None:
    text = visible_text(page(auth_client))
    assert "No history yet. A row is written each night" in text
    assert "Import from spreadsheet" in text
    assert "<polyline" not in page(auth_client)


def test_the_statement_says_the_end_and_the_change(
    auth_client: FlaskClient, three_rows: Portfolio
) -> None:
    html = page(auth_client)
    assert statement(html) == (
        "On 2 Jan 2027 you had S$ 1,500.00. That is S$ 300.00 more than it cost "
        "you, up 25.00%."
    )
    text = words(html)
    # From 1 Mar 2026, the first row of the year to 2 Jan 2027.
    assert (
        "Since 1 Mar 2026 that total has risen by S$ 500.00, and you are "
        "S$ 300.00 better off against cost." in text
    )
    assert "History begins on" not in text


def test_a_fall_is_said_as_one(auth_client: FlaskClient, portfolio: Portfolio) -> None:
    row(portfolio, "2026-12-01", "1100", "1000")
    row(portfolio, "2027-01-01", "900", "1000")
    text = words(page(auth_client))
    assert "S$ 100.00 less than it cost you, down 10.00%." in text
    assert "has fallen by S$ 200.00, and you are S$ 200.00 worse off" in text
    # The range reaches further back than the history does.
    assert "History begins on 1 Dec 2026." in text


def test_no_change_is_said_plainly(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    row(portfolio, "2026-12-01", "1100", "1000")
    row(portfolio, "2027-01-01", "1100", "1000")
    text = visible_text(page(auth_client))
    assert "that total has not changed, and you are where you were" in text


def test_one_row_has_no_change_and_no_chart(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    row(portfolio, "2027-01-01", "1100", "1000")
    html = page(auth_client)
    text = visible_text(html)
    assert "That is the only day recorded in this range" in text
    assert "<polyline" not in html
    assert "1 Jan 2027" in text


def test_ranges_are_links_and_a_year_is_the_default(
    auth_client: FlaskClient, three_rows: Portfolio
) -> None:
    for query, key in (("", "1y"), ("?range=all", "all"), ("?range=zz", "1y")):
        html = page(auth_client, query)
        current = re.findall(r'href="/history\?range=(\w+)"\s+aria-current', html)
        assert current == [key], query
    assert "1 Jun 2025" in visible_text(page(auth_client, "?range=all"))
    assert "1 Jun 2025" not in visible_text(page(auth_client))


def test_rows_are_newest_first_with_gain_and_percentage(
    auth_client: FlaskClient, three_rows: Portfolio
) -> None:
    html = page(auth_client, "?range=all")
    text = visible_text(html[html.index('id="days"') :])
    assert text.index("2 Jan 2027") < text.index("1 Mar 2026")
    assert "+25.00%" in text
    assert "S$ 1,200.00" in text


def test_every_money_figure_can_be_hidden(
    auth_client: FlaskClient, three_rows: Portfolio
) -> None:
    html = page(auth_client, "?range=all")
    bare = re.sub(r'<span class="amount-value">[^<]*</span>', "", html)
    assert "S$ " not in bare.replace("(S$)", "")
    assert not re.search(r"<(title|svg)[^>]*>[^<]*\d,\d{3}", bare)


def test_the_chart_is_drawn_without_inline_style_or_script(
    auth_client: FlaskClient, three_rows: Portfolio
) -> None:
    html = page(auth_client, "?range=all")
    assert "<polyline" in html
    assert " style=" not in html
    assert "data:" not in html
    assert re.search(r'role="img"\s+aria-label="Value and cost from 1 Jun 2025', html)


def test_dividends_by_period_with_a_fall_shown(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    row(portfolio, "2025-12-31", "1", "1", "100")
    row(portfolio, "2026-11-30", "1", "1", "140")
    row(portfolio, "2026-12-31", "1", "1", "135")
    html = page(auth_client)
    part = visible_text(
        html[html.index('id="dividends-title"') : html.index('id="days"')]
    )
    assert "Dec 2026 total went down −S$ 5.00" in part
    assert "Nov 2026 S$ 40.00" in part
    assert "S$ 35.00 in this range." in part


def test_gaps_are_counted(auth_client: FlaskClient, portfolio: Portfolio) -> None:
    row(portfolio, "2026-12-28", "1", "1")
    row(portfolio, "2027-01-01", "1", "1")
    assert "3 days in this range have no row." in visible_text(page(auth_client))


def test_skipped_days_are_said(auth_client: FlaskClient, three_rows: Portfolio) -> None:
    conn = three_rows.conn
    snapshots.record_skip(conn, date(2027, 1, 3), ("USD",))
    conn.commit()
    assert (
        "The history snapshot for 3 Jan 2027 was skipped: no exchange rate for USD."
        in visible_text(page(auth_client))
    )
    snapshots.record_skip(conn, date(2027, 1, 4), ("TWD",))
    conn.commit()
    assert (
        "2 history snapshots since 3 Jan 2027 were skipped: no exchange rate for "
        "TWD, USD." in visible_text(page(auth_client))
    )


def test_a_skip_is_said_before_there_is_any_row(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    snapshots.record_skip(portfolio.conn, date(2027, 1, 3), ("USD",))
    portfolio.conn.commit()
    assert "was skipped" in visible_text(page(auth_client))


def test_a_long_range_is_paged(auth_client: FlaskClient, portfolio: Portfolio) -> None:
    first = date(2026, 1, 1)
    for n in range(120):
        row(portfolio, first + timedelta(days=n), "100", "100")
    one = page(auth_client, "?range=all")
    assert one.count('class="day-row"') == 50
    assert "Page 1 of 3" in one
    assert "/history?range=all&amp;page=2#days" in one
    last = page(auth_client, "?range=all&page=99")
    assert "Page 3 of 3" in last
    assert last.count('class="day-row"') == 20
    for bad in ("x", "0", "-1"):
        assert "Page 1 of 3" in page(auth_client, f"?range=all&page={bad}")


def test_there_is_nothing_to_change(
    auth_client: FlaskClient, three_rows: Portfolio
) -> None:
    html = page(auth_client)
    main = html[html.index("<main") : html.index("</main>")]
    assert "<form" not in main
    assert auth_client.post("/history").status_code == 405


def test_it_is_in_more(auth_client: FlaskClient, three_rows: Portfolio) -> None:
    home = auth_client.get("/").get_data(as_text=True)
    assert re.search(r'href="/history"\s*>History</a>', home)
    assert re.search(
        r'href="/history"\s+aria-current="page">History</a>', page(auth_client)
    )
