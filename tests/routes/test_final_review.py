"""Faults found in the final review. All figures here are invented."""

import re
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from flask.testing import FlaskClient
from tests.routes.conftest import Portfolio
from tests.routes.conftest import sent as one_time_id
from tests.routes.test_instrument_routes import DETAILS
from tests.routes.test_summary_routes import visible_text
from tests.routes.test_transaction_routes import NEW, PREVIEW, form, rows, stamp

from main import create_app
from repository import instruments, prices
from setup import clock
from setup.config import Config
from setup.db import DB_FILENAME, connect

Freeze = Callable[[datetime], None]
# 20:00 UTC on the last day of a year is 04:00 on the first, in Singapore. The
# second is far enough off that the machine's own date cannot pass for it.
NEW_YEARS = [
    (datetime(2026, 12, 31, 20, tzinfo=UTC), date(2027, 1, 1)),
    (datetime(2030, 12, 31, 20, tzinfo=UTC), date(2031, 1, 1)),
]
MOMENT, SINGAPORE_DAY = NEW_YEARS[1]
UNSENDABLE = "This form could not be submitted. Reload the page and try again."


@pytest.fixture
def freeze(monkeypatch: pytest.MonkeyPatch) -> Freeze:
    def at(moment: datetime) -> None:
        monkeypatch.setattr(clock, "utc_now", lambda: moment)

    return at


@pytest.fixture
def orchid(portfolio: Portfolio) -> int:
    """100 units that cost 100."""
    new_id = portfolio.instrument("Orchid Bank")
    portfolio.txn(new_id, "Buy", "100", "1")
    return new_id


# --- today, where the owner is ------------------------------------------------


@pytest.mark.parametrize(("moment", "day"), NEW_YEARS)
def test_a_manual_price_saved_on_the_day_of_a_split_is_not_divided(
    auth_client: FlaskClient,
    portfolio: Portfolio,
    freeze: Freeze,
    moment: datetime,
    day: date,
) -> None:
    freeze(moment)
    held = portfolio.instrument("Northwind Tech")
    portfolio.txn(held, "Buy", "30", "60")
    portfolio.txn(
        held, "Split", "0", "0", day=day.isoformat(), ratio=str(Decimal(1) / 3)
    )
    data = DETAILS | one_time_id() | {"ticker": "", "manual_price": "186"}
    auth_client.post(f"/instruments/{held}", data=data)
    found = instruments.get(portfolio.conn, held)
    assert found
    assert found.manual_price_date == day
    text = visible_text(auth_client.get(f"/instruments/{held}").text)
    assert "S$ 186.00" in text
    assert "S$ 558.00" not in text
    assert "split-adjusted" not in text


def test_a_feed_price_of_the_day_of_a_split_is_already_post_split(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    held = portfolio.instrument("Northwind Tech")
    portfolio.txn(held, "Buy", "10", "300")
    portfolio.txn(held, "Split", "0", "0", day="2024-03-01", ratio="4")
    prices.set_price(portfolio.conn, held, date(2024, 3, 1), Decimal(100), "feed")
    portfolio.conn.commit()
    text = visible_text(auth_client.get(f"/instruments/{held}").text)
    assert "S$ 100.00" in text
    assert "S$ 25.00" not in text
    assert "split-adjusted" not in text


def test_a_date_after_today_in_the_zone_is_in_the_future(
    auth_client: FlaskClient, portfolio: Portfolio, orchid: int, freeze: Freeze
) -> None:
    freeze(MOMENT)
    # Whatever the browser says its date is.
    data = form(orchid, date="2031-01-02", client_today="2031-01-02")
    refused = auth_client.post(NEW, data=data)
    assert "Date cannot be in the future" in refused.text
    preview = auth_client.post(PREVIEW, json=data).get_json()
    assert preview["errors"]["date"] == "Date cannot be in the future"
    assert len(rows(portfolio)) == 1
    data = form(orchid, date="2031-01-01")
    assert auth_client.post(NEW, data=data).status_code == 302


def test_the_new_form_is_dated_today_in_the_zone(
    auth_client: FlaskClient, freeze: Freeze
) -> None:
    freeze(MOMENT)
    page = auth_client.get(NEW).text
    field = re.search(r'<input[^>]*name="date"[^>]*>', page)
    assert field
    assert 'value="2031-01-01"' in field[0]
    assert 'max="2031-01-01"' in field[0]


@pytest.mark.parametrize(("day", "is_stale"), [(28, False), (27, True)])
def test_prices_and_rates_age_by_the_date_in_the_zone(
    auth_client: FlaskClient,
    portfolio: Portfolio,
    freeze: Freeze,
    day: int,
    is_stale: bool,
) -> None:
    freeze(MOMENT)
    held = portfolio.instrument("Cobalt Cloud", "USD")
    portfolio.txn(held, "Buy", "10", "20")
    dated = date(2030, 12, day)
    prices.set_price(portfolio.conn, held, dated, Decimal(25), "feed")
    prices.set_rate(portfolio.conn, "USD-SGD", dated, Decimal("1.30"))
    portfolio.conn.commit()
    text = visible_text(auth_client.get("/").text)
    assert ("1 price is from" in text) == is_stale
    assert ("The exchange rate for US$ is from" in text) == is_stale


def test_the_demo_is_seeded_for_today_in_the_zone(
    config: Config, freeze: Freeze, tmp_path: Path
) -> None:
    freeze(MOMENT)
    demo = replace(
        config,
        demo=True,
        data_dir=tmp_path / "demo",
        timezone=ZoneInfo("America/Los_Angeles"),
    )
    create_app(demo)
    conn = connect(demo.data_dir / DB_FILENAME)
    newest = conn.execute("SELECT MAX(date) FROM fx_rates").fetchone()[0]
    conn.close()
    assert newest == "2030-12-31"


# --- three figures that agree ---------------------------------------------


def test_value_cost_and_gain_agree_to_the_cent_on_every_page(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    """Cost 4,358.275 is shown as 4,358.28, so the gain is 591.72, not .73."""
    held = portfolio.instrument("Northwind Tech", price="49.5")
    portfolio.txn(held, "Buy", "100", "43.58275")
    for path in ("/", "/holdings/SGD", f"/instruments/{held}"):
        text = visible_text(auth_client.get(path).text)
        assert "S$ 4,950.00" in text, path
        assert "S$ 591.72" in text, path
        assert "591.73" not in text, path
    holdings = visible_text(auth_client.get("/holdings/SGD").text)
    # The headline, the phone's card and the table.
    assert holdings.count("S$ 591.72") == 3


# --- a form without its id ------------------------------------------------


def bad_ids(data: dict[str, str]) -> list[dict[str, str]]:
    without = {k: v for k, v in data.items() if k != "submission_id"}
    return [without, without | {"submission_id": "short"}]


@pytest.mark.parametrize("action", ["new", "edit", "delete"])
def test_a_change_without_a_submission_id_writes_nothing(
    auth_client: FlaskClient, portfolio: Portfolio, orchid: int, action: str
) -> None:
    (row,) = rows(portfolio)
    path = NEW if action == "new" else f"/transactions/{row.id}/{action}"
    data = form(orchid, units="150", date="2024-01-02")
    if action != "new":
        data |= stamp(auth_client, row.id)
    for sent in bad_ids(data):
        response = auth_client.post(path, data=sent)
        assert response.status_code == 400
        assert UNSENDABLE in response.text
        # The form is there again, with an id that will be accepted.
        assert 'id="txn-form"' in response.text
        assert re.search(r'name="submission_id" value="[^"]{16,}"', response.text)
        assert rows(portfolio) == [row]
    assert (
        portfolio.conn.execute("SELECT COUNT(*) FROM undo_entries").fetchone()[0] == 0
    )


def test_a_stale_page_without_an_id_is_shown_what_is_stored_now(
    auth_client: FlaskClient, portfolio: Portfolio, orchid: int
) -> None:
    """Its old values must not come back with the current version beside them."""
    (row,) = rows(portfolio)
    left_open = stamp(auth_client, row.id)
    portfolio.conn.execute("UPDATE transactions SET remarks = 'from elsewhere'")
    portfolio.conn.commit()
    data = bad_ids(form(orchid, units="999") | left_open)[0]
    response = auth_client.post(f"/transactions/{row.id}/edit", data=data)
    assert response.status_code == 400
    assert "from elsewhere" in response.text
    assert 'value="999"' not in response.text


# --- yields and shares -------------------------------------------------------


def test_a_holding_that_pays_nothing_yields_zero(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    held = portfolio.instrument("Orchid Bank", price="2")
    portfolio.txn(held, "Buy", "10", "1")
    for path in ("/", f"/instruments/{held}"):
        assert "Yield on cost 0.00%" in visible_text(auth_client.get(path).text), path


def test_without_a_cost_there_is_no_yield(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    held = portfolio.instrument("Orchid Bank", price="2")
    portfolio.txn(held, "Buy", "10", "1")
    portfolio.txn(held, "Sell", "10", "2", day="2024-02-01")
    text = visible_text(auth_client.get(f"/instruments/{held}").text)
    assert "Yield on cost –" in text


def test_each_market_row_names_itself_and_its_share(
    auth_client: FlaskClient, two_markets: Portfolio
) -> None:
    """What the ring's legend said, the rows say now."""
    page = auth_client.get("/").text
    found = re.search(r'<ul class="market-list".*?</ul>', page, re.DOTALL)
    assert found, "no markets"
    items = re.findall(r"<li>(.*?)</li>", found[0], re.DOTALL)
    assert len(items) == 2
    for item, (label, share) in zip(
        items,
        [("SGD securities", "78.69%"), ("USD securities", "21.31%")],
        strict=True,
    ):
        assert visible_text(item).startswith(label)
        assert f"{share} of total" in visible_text(item)
