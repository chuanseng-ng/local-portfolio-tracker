"""Rows that counted holdings only, on History and the summary. All figures
invented."""

import re
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

import pytest
from flask.testing import FlaskClient
from tests.routes.conftest import Portfolio
from tests.routes.test_history_routes import dividend_part, page, row, words
from tests.routes.test_summary_history_chart import block, points, summary
from tests.routes.test_summary_routes import visible_text

from domain.cash import CashEntry
from domain.history import Day, comparable
from main import create_app
from repository import cash_entries, imports, snapshots
from setup.config import Config

LAST = date(2027, 1, 2)
TAG = '<span class="tag">holdings only</span>'


@pytest.fixture(autouse=True)
def now(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("routes.summary_routes.today", lambda: LAST)
    monkeypatch.setattr("routes.history_routes.today", lambda: LAST)


def holdings_only(portfolio: Portfolio, *days: str) -> None:
    """Rows as the app wrote them before it counted other holdings and cash."""
    for day in days:
        row(portfolio, day, "100", "90")
        portfolio.conn.execute(
            "UPDATE snapshots SET scope = 'holdings' WHERE date = ?", (day,)
        )
    portfolio.conn.commit()


def foot(html: str) -> str:
    found = re.findall(r'<p class="footnote scope-note">.*?</p>', html, re.S)
    assert len(found) <= 1
    return words(found[0]) if found else ""


@pytest.fixture
def stepped(portfolio: Portfolio) -> Portfolio:
    """Imported rows, two holdings-only ones, then whole ones again."""
    row(portfolio, "2026-12-28", "1000", "900")
    row(portfolio, "2026-12-29", "1010", "900")
    holdings_only(portfolio, "2026-12-30", "2026-12-31")
    row(portfolio, "2027-01-01", "1020", "900")
    row(portfolio, LAST, "1100", "900")
    return portfolio


def test_a_saved_row_counts_everything(portfolio: Portfolio) -> None:
    holdings_only(portfolio, "2027-01-02")
    assert [d.whole for d in snapshots.days(portfolio.conn)] == [False]
    row(portfolio, LAST, "100", "90")
    assert [d.whole for d in snapshots.days(portfolio.conn)] == [True]


def test_whole_rows_are_compared_unless_there_are_none() -> None:
    zero = Day(LAST, cost=0, value=0)  # type: ignore[arg-type]
    part = replace(zero, date=LAST - timedelta(days=1), whole=False)
    assert comparable([part, zero]) == [zero]
    assert comparable([part]) == [part]
    assert comparable([]) == []


def test_marked_rows_are_tagged_and_left_off_the_chart(
    auth_client: FlaskClient, stepped: Portfolio
) -> None:
    html = page(auth_client)
    assert len(points(html, "chart-value")) == 4
    # No step: the lowest mark is near the whole rows, not near 90.
    assert '<span class="amount-value">S$ 0</span>' not in html
    assert html.count(TAG) == 2
    assert foot(html) == (
        "2 days, up to 31 Dec 2026, counted holdings only. They are marked below, "
        "and left off the chart and out of the change above."
    )
    text = visible_text(html)
    assert "S$ 100.00" in text  # the stored figure is still in the table
    # The marked days have rows, so they are not days without one.
    assert "no row" not in text
    assert "Each row without that mark counts holdings, other holdings and cash." in (
        text
    )
    assert "can step up" not in text


def test_the_change_is_between_whole_rows(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    holdings_only(portfolio, "2026-12-30")
    row(portfolio, "2027-01-01", "1000", "900")
    row(portfolio, LAST, "1100", "900")
    html = page(auth_client, "?range=all")
    text = words(html)
    assert "Since 1 Jan 2027 that total has risen by S$ 100.00" in text
    assert foot(html) == (
        "1 day, 30 Dec 2026, counted holdings only. It is marked below, and left "
        "off the chart and out of the change above."
    )
    assert "Value and cost from 1 Jan 2027 to 2 Jan 2027." in html


def test_history_begins_with_the_first_row_of_any_kind(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    holdings_only(portfolio, "2026-12-30")
    row(portfolio, "2027-01-01", "1000", "900")
    row(portfolio, LAST, "1100", "900")
    assert "History begins on 30 Dec 2026." in visible_text(page(auth_client))


def test_the_latest_rows_marked(auth_client: FlaskClient, portfolio: Portfolio) -> None:
    orchid = portfolio.instrument("Orchid Bank")
    portfolio.txn(orchid, "Buy", "100", "10")
    portfolio.txn(orchid, "Div", "100", "0.40", day="2026-12-31")
    portfolio.txn(orchid, "Div", "100", "0.80", day="2027-01-03")
    row(portfolio, "2026-12-28", "1000", "900")
    row(portfolio, "2026-12-29", "1100", "900")
    holdings_only(portfolio, "2026-12-30", "2027-01-02")
    html = page(auth_client)
    assert "On 29 Dec 2026 you had" in words(html)
    assert html.count(TAG) == 2
    assert foot(html).startswith("2 days, up to 2 Jan 2027, counted holdings only.")
    part = dividend_part(html)
    # Counted to today, past the day the chart ends on.
    assert "S$ 40.00 in dividends." in part
    assert "the chart ends on 29 Dec 2026 and the table on 2 Jan 2027." in part
    assert "Dividends dated after 2 Jan 2027 are not counted yet." in part
    assert "no row" not in visible_text(html)


def test_one_whole_row_among_marked_ones(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    holdings_only(portfolio, "2026-12-30", "2026-12-31")
    row(portfolio, LAST, "1100", "900")
    html = page(auth_client)
    assert (
        "That is the only day in this range that counts other holdings and cash, "
        "so there is no change to show yet." in words(html)
    )
    assert "<polyline" not in html
    assert foot(html) == (
        "2 days, up to 31 Dec 2026, counted holdings only. They are marked below."
    )


@pytest.mark.parametrize(
    ("days", "note"),
    [
        (
            ("2026-12-30", "2026-12-31"),
            "All 2 days in this range counted holdings only. They are marked below.",
        ),
        (
            ("2026-12-31",),
            "The only day in this range counted holdings only. It is marked below.",
        ),
    ],
)
def test_when_every_row_is_marked_they_are_drawn(
    auth_client: FlaskClient,
    portfolio: Portfolio,
    days: tuple[str, ...],
    note: str,
) -> None:
    holdings_only(portfolio, *days)
    html = page(auth_client)
    assert foot(html) == note
    assert html.count(TAG) == len(days)
    assert "left off" not in visible_text(html)
    assert ("<polyline" in html) is (len(days) > 1)


@pytest.mark.parametrize("key", ["1m", "6m", "1y", "all"])
def test_every_range_leaves_marked_rows_off(
    auth_client: FlaskClient, stepped: Portfolio, key: str
) -> None:
    html = page(auth_client, f"?range={key}")
    assert len(points(html, "chart-value")) == 4
    assert html.count(TAG) == 2


def test_nothing_is_said_when_no_row_in_range_is_marked(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    holdings_only(portfolio, "2026-06-01")
    row(portfolio, "2027-01-01", "1000", "900")
    row(portfolio, LAST, "1100", "900")
    html = page(auth_client, "?range=1m")
    assert TAG not in html
    assert foot(html) == ""
    text = visible_text(html)
    assert "Each row counts holdings, other holdings and cash." in text
    assert "holdings only" not in text


def test_the_summary_chart_leaves_marked_rows_off(
    auth_client: FlaskClient, stepped: Portfolio
) -> None:
    cash_entries.add(
        stepped.conn,
        CashEntry(None, LAST, "Inflow", "Money Injection", 5),  # type: ignore[arg-type]
    )
    stepped.conn.commit()
    assert len(points(block(summary(auth_client)), "chart-value")) == 4


def test_the_year_read_ends_at_the_latest_whole_row(portfolio: Portfolio) -> None:
    row(portfolio, "2025-01-02", "900", "800")
    row(portfolio, "2026-01-01", "900", "800")
    holdings_only(portfolio, "2026-06-01")
    found = snapshots.recent(portfolio.conn)
    assert [d.date for d in found][0] == date(2025, 1, 2)


def test_the_app_marks_the_rows_when_it_starts(
    config: Config, portfolio: Portfolio
) -> None:
    conn = portfolio.conn
    conn.execute(
        "UPDATE schema_migrations SET applied_at = '2026-01-01 00:00:00' "
        "WHERE name LIKE '0001_%'"
    )
    conn.execute(
        "UPDATE schema_migrations SET applied_at = '2027-01-02 12:00:00' "
        "WHERE name LIKE '0008_%'"
    )
    cash_entries.add(
        conn,
        CashEntry(None, LAST, "Inflow", "Money Injection", 5),  # type: ignore[arg-type]
    )
    row(portfolio, "2027-01-01", "100", "90")
    conn.execute("UPDATE snapshots SET scope = NULL")
    conn.commit()
    create_app(config)
    assert [d.whole for d in snapshots.days(conn)] == [False]


def test_a_row_that_cannot_be_told_is_said(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    conn = portfolio.conn
    conn.execute(
        "UPDATE schema_migrations SET applied_at = '2026-01-01 00:00:00' "
        "WHERE name LIKE '0001_%'"
    )
    conn.execute(
        "UPDATE schema_migrations SET applied_at = '2027-01-02 12:00:00' "
        "WHERE name LIKE '0008_%'"
    )
    imports.create_run(
        conn,
        datetime(2026, 12, 30, 12, tzinfo=UTC),
        "invented.xlsx",
        {},
        [],
        [],
    )
    row(portfolio, "2026-12-30", "100", "90")
    row(portfolio, LAST, "1100", "900")
    said = (
        "Each row counts holdings, other holdings and cash, except perhaps that of "
        "30 Dec 2026, the day of the import: the app cannot tell whether it or the "
        "spreadsheet wrote that row, and one it wrote itself before the upgrade "
        "counts holdings only. CPF and SRS are not in any row."
    )
    assert said in visible_text(page(auth_client))

    holdings_only(portfolio, "2026-12-29")
    text = visible_text(page(auth_client))
    assert (
        "Each row without that mark counts holdings, other holdings and cash, "
        "except perhaps that of 30 Dec 2026, " in text
    )


def dividends_on(
    client: FlaskClient,
    portfolio: Portfolio,
    monkeypatch: pytest.MonkeyPatch,
    query: str = "",
) -> str:
    """The dividends part on 6 Jan 2027, with a dividend paid that day."""
    monkeypatch.setattr("routes.history_routes.today", lambda: date(2027, 1, 6))
    orchid = portfolio.instrument("Orchid Bank")
    portfolio.txn(orchid, "Buy", "100", "10")
    portfolio.txn(orchid, "Div", "100", "0.04", day="2027-01-06")
    return dividend_part(page(client, query))


@pytest.mark.parametrize(
    ("whole", "marked", "said"),
    [
        # The latest rows are marked: listed, but not drawn.
        (
            ("2026-12-28", "2026-12-29"),
            ("2026-12-30",),
            "the chart ends on 29 Dec 2026 and the table on 30 Dec 2026.",
        ),
        # The same with one whole day, so there is no chart to speak of.
        (("2026-12-29",), ("2026-12-30",), "the table ends on 30 Dec 2026."),
        # Every row is marked, so they are what is drawn.
        ((), ("2026-12-29", "2026-12-30"), "the chart and table end on 30 Dec 2026."),
    ],
)
def test_where_the_chart_and_table_end_with_marked_latest_rows(
    auth_client: FlaskClient,
    portfolio: Portfolio,
    monkeypatch: pytest.MonkeyPatch,
    whole: tuple[str, ...],
    marked: tuple[str, ...],
    said: str,
) -> None:
    for day in whole:
        row(portfolio, day, "1000", "900")
    holdings_only(portfolio, *marked)
    part = dividends_on(auth_client, portfolio, monkeypatch)
    assert "S$ 4.00 in dividends." in part
    assert f"to 6 Jan 2027; {said}" in part


def test_dividends_are_counted_from_a_marked_earliest_row(
    auth_client: FlaskClient, portfolio: Portfolio, monkeypatch: pytest.MonkeyPatch
) -> None:
    holdings_only(portfolio, "2026-12-27")
    row(portfolio, "2026-12-28", "1000", "900")
    row(portfolio, "2026-12-29", "1000", "900")
    part = dividends_on(auth_client, portfolio, monkeypatch, "?range=all")
    assert (
        "Dividends are counted from 27 Dec 2026 to 6 Jan 2027; the chart and table "
        "end on 29 Dec 2026." in part
    )
