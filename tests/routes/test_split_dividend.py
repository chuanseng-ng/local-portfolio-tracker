"""A typed yearly dividend from before a split. All figures here are invented."""

from decimal import Decimal

import pytest
from flask.testing import FlaskClient
from tests.conftest import today
from tests.routes.conftest import Portfolio
from tests.routes.test_dividend_routes import (
    ago,
    answered,
    day,
    held,
    line,
    page,
    sentence,
)
from tests.routes.test_summary_routes import visible_text
from tests.routes.test_transaction_routes import NEW, form, undo

from domain.holdings import Holding, load_holding
from domain.snapshot import take_snapshot
from repository import instruments


def split(portfolio: Portfolio, instrument_id: int, ratio: str, days: int = 5) -> None:
    portfolio.txn(
        instrument_id, "Split", "0", "0", day=ago(days).isoformat(), ratio=ratio
    )


def holding(portfolio: Portfolio, instrument_id: int) -> Holding:
    instrument = instruments.get(portfolio.conn, instrument_id)
    assert instrument
    return load_holding(portfolio.conn, instrument, today())


def split_sentence(client: FlaskClient, instrument_id: int) -> str:
    text = page(client, instrument_id)
    if 'class="soft mt-2 dividend-split"' not in text:
        return ""
    found = text.split('class="soft mt-2 dividend-split">', 1)[1].split("</p>")[0]
    return visible_text(found)


def test_a_split_after_the_figure_divides_it(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    new_id = held(portfolio, manual="3.6", entered=10)
    split(portfolio, new_id, "10")
    assert line(auth_client, new_id, "Expected yearly dividends") == "S$ 360.00"
    assert line(auth_client, new_id, "Yield on cost") == "36.00%"
    assert split_sentence(auth_client, new_id) == (
        f"Your figure of S$ 3.60 per unit was typed on {day(10)}, before a split, "
        "so it has been adjusted to S$ 0.36 per unit."
    )


@pytest.mark.parametrize("days", [10, 3])
def test_a_figure_of_the_split_day_or_later_is_used_as_typed(
    auth_client: FlaskClient, portfolio: Portfolio, days: int
) -> None:
    new_id = held(portfolio, manual="0.36", entered=days)
    split(portfolio, new_id, "10", days=10)
    assert line(auth_client, new_id, "Expected yearly dividends") == "S$ 360.00"
    assert split_sentence(auth_client, new_id) == ""


def test_every_later_split_counts(portfolio: Portfolio) -> None:
    new_id = held(portfolio, manual="3.6", entered=30)
    split(portfolio, new_id, "2", days=40)  # before the figure: not applied
    split(portfolio, new_id, "2", days=20)
    split(portfolio, new_id, "3", days=10)
    assert holding(portfolio, new_id).dividend.per_unit == Decimal("0.6")


def test_a_reverse_split_multiplies_it(portfolio: Portfolio) -> None:
    new_id = held(portfolio, manual="0.05", entered=10)
    split(portfolio, new_id, "0.1")
    found = holding(portfolio, new_id)
    assert found.dividend.per_unit == Decimal("0.5")
    assert found.valuation.expected_annual_dividends == Decimal("5")


def test_a_figure_with_no_date_is_left_as_it_is(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    new_id = held(portfolio, manual="0.36")  # as one from a spreadsheet
    split(portfolio, new_id, "10")
    assert line(auth_client, new_id, "Expected yearly dividends") == "S$ 360.00"
    assert split_sentence(auth_client, new_id) == ""


def test_undoing_the_split_restores_the_figure(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    new_id = held(portfolio, manual="3.6", entered=10)
    data = form(
        new_id,
        type="Split",
        date=ago(5).isoformat(),
        split_new="10",
        split_old="1",
    )
    saved = auth_client.post(NEW, data=data, follow_redirects=True).text
    assert holding(portfolio, new_id).dividend.per_unit == Decimal("0.36")
    assert "Undone" in undo(auth_client, saved).text
    assert holding(portfolio, new_id).dividend.per_unit == Decimal("3.6")
    assert split_sentence(auth_client, new_id) == ""


def test_saving_other_details_does_not_undo_the_adjustment(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    new_id = held(portfolio, manual="3.6", entered=10)
    split(portfolio, new_id, "10")
    instruments.update_details(
        portfolio.conn,
        new_id,
        category="Dividend",
        sector=None,
        ticker=None,
        manual_price=Decimal("12"),
        annual_dividend_per_unit=Decimal("3.6"),
        today=today(),
    )
    portfolio.conn.commit()
    assert holding(portfolio, new_id).dividend.per_unit == Decimal("0.36")


@pytest.mark.parametrize("unlisted", [False, True])
def test_the_adjustment_is_said_whatever_the_feed_says(
    auth_client: FlaskClient, portfolio: Portfolio, unlisted: bool
) -> None:
    new_id = held(portfolio, manual="3.6", entered=10)
    portfolio.conn.execute(
        "UPDATE instruments SET unlisted = ? WHERE id = ?", (unlisted, new_id)
    )
    portfolio.conn.commit()
    split(portfolio, new_id, "10")
    assert "adjusted to S$ 0.36 per unit" in split_sentence(auth_client, new_id)


def test_the_feed_sentence_shows_the_adjusted_figure_when_it_is_used(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    new_id = held(portfolio, manual="3.6", entered=10)
    answered(portfolio, new_id, "3", 2, 50)  # checked today, after the split
    split(portfolio, new_id, "10")
    assert "Using your figure of S$ 0.36 (split-adjusted) per unit" in sentence(
        auth_client, new_id
    )
    assert line(auth_client, new_id, "Expected yearly dividends") == "S$ 360.00"


def test_the_feed_sentence_shows_the_adjusted_figure_when_it_is_not_used(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    new_id = held(portfolio, manual="3.6", entered=100)
    answered(portfolio, new_id, "0.3", 2, 50)
    split(portfolio, new_id, "10")
    assert "Your figure of S$ 0.36 (split-adjusted) is older" in sentence(
        auth_client, new_id
    )


def test_the_box_says_it_takes_the_figure_as_it_stands(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    new_id = held(portfolio, manual="3.6", entered=10)
    answered(portfolio, new_id, "0.3", 2, 5)
    hint = "The figure in the box is then used as it stands, with no split adjustment."
    assert hint not in page(auth_client, new_id)
    split(portfolio, new_id, "10")
    assert hint in page(auth_client, new_id)


def test_the_summary_and_the_history_row_agree(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    new_id = held(portfolio, manual="3.6", entered=10)
    split(portfolio, new_id, "10")
    summary = auth_client.get("/").text

    def total(label: str) -> str:
        return visible_text(summary.split(f"<dt>{label}</dt>")[1].split("</div>")[0])

    assert total("Expected yearly dividends") == "S$ 360.00"
    assert total("Yield on cost") == "36.00%"
    assert not take_snapshot(portfolio.conn, today())  # nothing was left out
    (row,) = portfolio.conn.execute(
        "SELECT expected_annual_dividends FROM snapshots"
    ).fetchall()
    assert Decimal(row[0]) == 360
