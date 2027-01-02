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


@pytest.fixture(autouse=True)
def pinned_today(monkeypatch: pytest.MonkeyPatch) -> None:
    """The rows here have fixed dates, and what is said depends on how old the
    latest is. A test that needs another day calls ``on``."""
    on(monkeypatch, "2027-01-02")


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


def dividend_part(html: str) -> str:
    return visible_text(
        html[html.index('id="dividends-title"') : html.index('id="days"')]
    )


def money_in(text: str) -> list[Decimal]:
    return [D(found.replace(",", "")) for found in re.findall(r"S\$ ([\d,.]+)", text)]


def test_dividends_are_the_dated_entries_not_the_running_total(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    orchid = portfolio.instrument("Orchid Bank")
    portfolio.txn(orchid, "Buy", "100", "10")
    portfolio.txn(orchid, "Div", "100", "0.40", day="2026-11-16")
    portfolio.txn(orchid, "Div", "100", "0.05", day="2026-12-31")
    # The running totals say otherwise, and are not asked.
    row(portfolio, "2026-01-02", "1", "1", "900")
    row(portfolio, "2027-01-02", "1", "1", "100")
    part = dividend_part(page(auth_client))
    assert "Dec 2026 S$ 5.00" in part
    assert "Nov 2026 S$ 40.00" in part
    assert "S$ 45.00 in this range." in part
    assert "went down" not in part
    assert "running total" not in part
    assert "exchange rate" not in part


def test_a_move_in_the_exchange_rate_is_not_a_dividend(
    auth_client: FlaskClient, portfolio: Portfolio, monkeypatch: pytest.MonkeyPatch
) -> None:
    on(monkeypatch, "2026-12-29")  # the latest row's day
    cobalt = portfolio.instrument("Cobalt Cloud", "USD")
    portfolio.txn(cobalt, "Buy", "100", "10")
    portfolio.txn(cobalt, "Div", "100", "2", day="2023-05-02")
    for day, collected in enumerate(("260", "270", "240", "280", "280"), 25):
        row(portfolio, f"2026-12-{day}", "1", "1", collected)
    portfolio.rate("USD-SGD", "1.40")
    html = page(auth_client, "?range=1m")
    assert "S$ 0.00 in this range." in dividend_part(html)
    assert "dividend-list" not in html


def test_a_foreign_dividend_is_said_to_be_at_the_latest_rate(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    cobalt = portfolio.instrument("Cobalt Cloud", "USD")
    portfolio.txn(cobalt, "Buy", "100", "10")
    portfolio.txn(cobalt, "Div", "100", "2", day="2026-12-01")
    # Older than converts a price, and still the rate the summary uses.
    portfolio.rate("USD-SGD", "1.40", age_days=30)
    row(portfolio, "2027-01-02", "1", "1")
    part = dividend_part(page(auth_client))
    assert "S$ 280.00 in this range." in part
    assert (
        "Foreign dividends are converted at the latest exchange rate, not the "
        "rate on the day paid." in part
    )


def test_a_currency_with_no_rate_is_left_out_and_said(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    orchid = portfolio.instrument("Orchid Bank")
    portfolio.txn(orchid, "Buy", "100", "10")
    portfolio.txn(orchid, "Div", "100", "0.40", day="2026-11-16")
    cobalt = portfolio.instrument("Cobalt Cloud", "USD")
    portfolio.txn(cobalt, "Buy", "100", "10")
    portfolio.txn(cobalt, "Div", "100", "2", day="2026-12-01")
    row(portfolio, "2027-01-02", "1", "1")
    part = dividend_part(page(auth_client))
    assert "S$ 40.00 in this range." in part
    assert (
        "There is no exchange rate for US$, so dividends in US$ are left out." in part
    )
    assert "Dec 2026" not in part


def on(monkeypatch: pytest.MonkeyPatch, day: str) -> None:
    monkeypatch.setattr("routes.history_routes.today", lambda: date.fromisoformat(day))


@pytest.fixture
def paid_since(portfolio: Portfolio) -> Portfolio:
    """A dividend on the latest row's day, one today and one dated tomorrow."""
    orchid = portfolio.instrument("Orchid Bank")
    portfolio.txn(orchid, "Buy", "100", "10")
    for day, price in (
        ("2027-01-02", "0.01"),
        ("2027-01-06", "0.04"),
        ("2027-01-07", "0.08"),
    ):
        portfolio.txn(orchid, "Div", "100", price, day=day)
    row(portfolio, "2026-12-01", "1", "1")
    row(portfolio, "2027-01-02", "1", "1")
    return portfolio


@pytest.mark.parametrize(
    ("key", "begin"),
    [
        ("1m", "2 Dec 2026"),
        ("6m", "2 Jul 2026"),
        ("1y", "2 Jan 2026"),
        # All: from the earliest row, as no dividend is older.
        ("all", "1 Dec 2026"),
    ],
)
def test_dividends_since_the_latest_day_are_counted(
    auth_client: FlaskClient,
    paid_since: Portfolio,
    monkeypatch: pytest.MonkeyPatch,
    key: str,
    begin: str,
) -> None:
    on(monkeypatch, "2027-01-06")
    html = page(auth_client, f"?range={key}")
    part = dividend_part(html)
    assert "S$ 5.00 in dividends." in part
    assert "in this range" not in part
    assert (
        f"Dividends are counted from {begin} to 6 Jan 2027; the chart and table "
        "end on 2 Jan 2027." in part
    )
    assert "Dividends dated after 6 Jan 2027 are not counted yet." in part
    # No row is made up for the days since.
    assert "6 Jan 2027" not in visible_text(html[html.index('id="days"') :])


def test_nothing_is_said_when_the_latest_day_is_today(
    auth_client: FlaskClient, paid_since: Portfolio, monkeypatch: pytest.MonkeyPatch
) -> None:
    on(monkeypatch, "2027-01-02")
    part = dividend_part(page(auth_client))
    assert "S$ 1.00 in this range." in part
    assert "Dividends are counted from" not in part
    assert "Dividends dated after 2 Jan 2027 are not counted yet." in part


@pytest.mark.parametrize(
    ("key", "latest", "today_", "begin", "said"),
    [
        ("1y", "2026-12-01", "2027-01-15", "1 Dec 2025", "15 Jan 2027"),
        ("1m", "2026-10-01", "2027-01-02", "1 Sep 2026", "2 Jan 2027"),
    ],
)
def test_stale_rows_give_both_ends_of_the_dividend_period(
    auth_client: FlaskClient,
    portfolio: Portfolio,
    monkeypatch: pytest.MonkeyPatch,
    key: str,
    latest: str,
    today_: str,
    begin: str,
    said: str,
) -> None:
    on(monkeypatch, today_)
    orchid = portfolio.instrument("Orchid Bank")
    portfolio.txn(orchid, "Buy", "100", "10")
    portfolio.txn(orchid, "Div", "100", "0.04", day=today_)
    row(portfolio, latest, "1", "1")
    part = dividend_part(page(auth_client, f"?range={key}"))
    ended = f"{date.fromisoformat(latest):%-d %b %Y}"
    assert "S$ 4.00 in dividends." in part
    assert "in this range" not in part
    assert (
        f"Dividends are counted from {begin} to {said}; the chart and table end "
        f"on {ended}." in part
    )


def test_with_no_rows_a_dividend_changes_nothing(
    auth_client: FlaskClient, portfolio: Portfolio, monkeypatch: pytest.MonkeyPatch
) -> None:
    on(monkeypatch, "2027-01-02")
    orchid = portfolio.instrument("Orchid Bank")
    portfolio.txn(orchid, "Buy", "100", "10")
    portfolio.txn(orchid, "Div", "100", "0.40", day="2027-01-02")
    text = visible_text(page(auth_client))
    assert "No history yet. A row is written each night" in text
    assert "in this range" not in text


@pytest.fixture
def paid_out(portfolio: Portfolio) -> Portfolio:
    """Dividends in three currencies, from holdings of every standing."""
    orchid = portfolio.instrument("Orchid Bank")
    cobalt = portfolio.instrument("Cobalt Cloud", "USD")
    amber = portfolio.instrument("Amber Trust", "GBP")
    for n, holding in enumerate((orchid, cobalt, amber)):
        portfolio.txn(holding, "Buy", "1000", "10", day="2021-01-04")
        for month in range(1, 13):
            portfolio.txn(holding, "Div", "333", f"0.0{n}7", day=f"2026-{month:02d}-15")
        portfolio.txn(holding, "Div", "7", "0.135", day="2022-03-01")
    portfolio.conn.execute(
        "UPDATE instruments SET archived = 1, expired_on = '2026-12-30' WHERE id = ?",
        (cobalt,),
    )
    portfolio.conn.execute("UPDATE instruments SET unlisted = 1 WHERE id = ?", (amber,))
    portfolio.rate("USD-SGD", "1.3333")
    portfolio.rate("GBP-SGD", "1.7171")
    # The rows begin long after the first dividend.
    row(portfolio, "2026-12-01", "1", "1")
    row(portfolio, "2027-01-02", "1", "1")
    return portfolio


def test_all_agrees_with_the_summary_to_the_cent(
    auth_client: FlaskClient, paid_out: Portfolio
) -> None:
    summary = visible_text(auth_client.get("/").get_data(as_text=True))
    collected = re.search(r"Dividends collected (S\$ [\d,.]+)", summary)
    assert collected
    part = dividend_part(page(auth_client, "?range=all"))
    assert f"{collected.group(1)} in this range." in part


@pytest.mark.parametrize("key", ["1m", "6m", "1y", "all"])
def test_the_periods_add_up_to_the_range_total(
    auth_client: FlaskClient, paid_out: Portfolio, key: str
) -> None:
    html = page(auth_client, f"?range={key}")
    part = dividend_part(html)
    total = money_in(part.partition(" in this range.")[0])
    listed = visible_text(
        html[html.index('class="dividend-list"') : html.index('id="days"')]
    ).partition(" Foreign dividends")[0]
    assert total[0] > 0
    assert sum(money_in(listed)) == total[0]


@pytest.mark.parametrize("cost", ["0", "-200"])
def test_no_percentage_on_a_cost_of_nothing_or_less(
    auth_client: FlaskClient, portfolio: Portfolio, cost: str
) -> None:
    row(portfolio, "2026-12-01", "250", cost)
    row(portfolio, "2027-01-01", "250", cost)
    html = page(auth_client)
    assert "more than it cost you." in statement(html)
    assert "%" not in statement(html)
    assert "%" not in visible_text(html[html.index('id="days"') :])


def test_no_percentage_when_value_and_cost_are_both_negative(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    row(portfolio, "2026-12-01", "-100", "-200")
    row(portfolio, "2027-01-01", "-100", "-200")
    html = page(auth_client)
    assert "S$ 100.00 more than it cost you." in statement(html)
    assert "%" not in visible_text(html[html.index('id="days"') :])


def test_since_names_the_row_compared_with_in_a_sparse_history(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    row(portfolio, "2026-03-01", "1000", "900")
    row(portfolio, "2027-01-02", "1500", "900")
    month = visible_text(page(auth_client, "?range=1m"))
    assert "That is the only day recorded in this range" in month
    assert "Since" not in month
    for key in ("1y", "all"):
        text = words(page(auth_client, f"?range={key}"))
        assert "Since 1 Mar 2026 that total has risen by S$ 500.00" in text


def axis(html: str) -> list[str]:
    start, end = 'class="chart-scale"', '<svg class="chart-plot'
    scale = html[html.index(start) : html.index(end)]
    return re.findall(r'<span class="amount-value">([^<]*)</span>', scale)


@pytest.mark.parametrize(
    ("value", "cost", "marks"),
    [
        ("0", "0", ["S$ 2", "S$ 1", "S$ 0"]),
        ("5000", "5000", ["S$ 5.1k", "S$ 5k", "S$ 4.9k"]),
        ("-100", "-100", ["−S$ 90", "−S$ 100", "−S$ 110"]),
    ],
)
def test_a_flat_history_has_a_sensible_axis(
    auth_client: FlaskClient,
    portfolio: Portfolio,
    value: str,
    cost: str,
    marks: list[str],
) -> None:
    row(portfolio, "2026-12-01", value, cost)
    row(portfolio, "2027-01-01", value, cost)
    assert axis(page(auth_client)) == marks


def test_negative_values_have_marks_below_nought(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    row(portfolio, "2026-12-01", "-300", "100")
    row(portfolio, "2027-01-01", "200", "100")
    marks = axis(page(auth_client))
    assert marks[0] == "S$ 200"
    assert marks[-1] == "−S$ 300"


def test_a_range_given_twice_takes_the_first(
    auth_client: FlaskClient, three_rows: Portfolio
) -> None:
    html = page(auth_client, "?range=1m&range=all")
    assert re.findall(r'href="/history\?range=(\w+)"\s+aria-current', html) == ["1m"]


def test_each_range_link_has_one_name(
    auth_client: FlaskClient, three_rows: Portfolio
) -> None:
    html = page(auth_client)
    read = re.sub(r'<span aria-hidden="true">[^<]*</span>', "", html)
    links = re.findall(r'<a [^>]*href="/history\?range=\w+"[^>]*>.*?</a>', read, re.S)
    assert [visible_text(link) for link in links] == [
        "1 month",
        "6 months",
        "1 year",
        "All",
    ]


def test_the_note_says_what_a_row_counts(
    auth_client: FlaskClient, three_rows: Portfolio
) -> None:
    text = visible_text(page(auth_client))
    assert "Each row counts holdings, other holdings and cash." in text
    assert "CPF and SRS are not in it." in text
    assert (
        "Days the app recorded before it kept other holdings and cash counted "
        "holdings only, so the lines can step up where that changed." in text
    )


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
