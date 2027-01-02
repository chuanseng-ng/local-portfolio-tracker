"""A typed yearly dividend from before a split. All figures here are invented."""

from decimal import Decimal

import pytest
from flask.testing import FlaskClient
from tests.conftest import today
from tests.routes.conftest import Portfolio, sent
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
    assert "has not been adjusted" in split_sentence(auth_client, new_id)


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


def save(client: FlaskClient, instrument_id: int, figure: str, **more: str) -> None:
    response = client.post(
        f"/instruments/{instrument_id}",
        data=sent()
        | {
            "category": "Dividend",
            "sector": "",
            "ticker": "",
            "manual_price": "",
            "annual_dividend_per_unit": figure,
        }
        | more,
    )
    assert response.status_code == 302


def stored(portfolio: Portfolio, instrument_id: int) -> tuple[Decimal, object]:
    found = instruments.get(portfolio.conn, instrument_id)
    assert found
    assert found.annual_dividend_per_unit is not None
    return found.annual_dividend_per_unit, found.dividend_date


USE_MINE = {"use_my_dividend": "1"}
PER_NEW_UNIT = {"dividend_per_new_unit": "1"}
PER_NEW_UNIT_LABEL = "This figure is already per unit after the split"


def form_text(client: FlaskClient, instrument_id: int) -> str:
    return " ".join(visible_text(page(client, instrument_id)).split())


def test_the_feed_box_saves_the_adjusted_figure_when_it_was_not_changed(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    new_id = held(portfolio, manual="3.6", entered=10)
    split(portfolio, new_id, "10")
    answered(portfolio, new_id, "0.3", 2, 3)
    save(auth_client, new_id, "3.6", **USE_MINE)
    assert stored(portfolio, new_id) == (Decimal("0.36"), today())
    assert line(auth_client, new_id, "Expected yearly dividends") == "S$ 360.00"


def test_the_saved_adjusted_figure_keeps_the_places_that_can_be_typed(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    new_id = held(portfolio, manual="1", entered=10)
    split(portfolio, new_id, "3")
    save(auth_client, new_id, "1", **USE_MINE)
    assert stored(portfolio, new_id)[0] == Decimal("0.333333")
    save(auth_client, new_id, "0.333333")  # what the box now shows is accepted


def test_the_feed_box_saves_a_changed_figure_as_typed(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    new_id = held(portfolio, manual="3.6", entered=10)
    split(portfolio, new_id, "10")
    save(auth_client, new_id, "0.5", **USE_MINE)
    assert stored(portfolio, new_id) == (Decimal("0.5"), today())


def test_a_plain_save_leaves_the_figure_and_its_date(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    new_id = held(portfolio, manual="3.6", entered=10)
    split(portfolio, new_id, "10")
    save(auth_client, new_id, "3.6", sector="Banks")
    assert stored(portfolio, new_id) == (Decimal("3.6"), ago(10))
    assert holding(portfolio, new_id).dividend.per_unit == Decimal("0.36")


@pytest.mark.parametrize("unlisted", [False, True])
def test_the_figure_can_be_confirmed_as_per_new_unit(
    auth_client: FlaskClient, portfolio: Portfolio, unlisted: bool
) -> None:
    new_id = held(portfolio, manual="3.6", entered=10)
    split(portfolio, new_id, "10")
    assert PER_NEW_UNIT_LABEL in form_text(auth_client, new_id)
    more = dict(PER_NEW_UNIT)
    if unlisted:
        more |= {"unlisted": "1", "manual_price": "12"}
    save(auth_client, new_id, "3.6", **more)
    assert stored(portfolio, new_id) == (Decimal("3.6"), today())
    assert holding(portfolio, new_id).dividend.per_unit == Decimal("3.6")
    assert PER_NEW_UNIT_LABEL not in form_text(auth_client, new_id)


def test_the_confirmation_wins_over_the_feed_box(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    new_id = held(portfolio, manual="3.6", entered=10)
    split(portfolio, new_id, "10")
    save(auth_client, new_id, "3.6", **USE_MINE, **PER_NEW_UNIT)
    assert stored(portfolio, new_id) == (Decimal("3.6"), today())


def test_the_form_says_which_figure_the_box_holds(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    new_id = held(portfolio, manual="3.6", entered=10)
    answered(portfolio, new_id, "0.3", 2, 5)
    before = form_text(auth_client, new_id)
    assert PER_NEW_UNIT_LABEL not in before
    assert "as you typed it" not in before
    split(portfolio, new_id, "10")
    after = form_text(auth_client, new_id)
    assert (
        "The box holds your figure as you typed it, before the split; "
        "it counts as S$ 0.36 per unit now." in after
    )
    assert "Left unchanged, the figure saved is the adjusted S$ 0.36" in after
    assert "with no split adjustment" not in after


def test_a_figure_with_no_date_is_said_to_be_unadjusted(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    new_id = held(portfolio, manual="3.6")  # as one from a spreadsheet
    assert split_sentence(auth_client, new_id) == ""
    assert PER_NEW_UNIT_LABEL not in form_text(auth_client, new_id)
    split(portfolio, new_id, "10")
    assert split_sentence(auth_client, new_id) == (
        "Your figure of S$ 3.60 per unit has no date, so it has not been adjusted "
        "for the split: if it is from before the split, type the figure per new "
        'unit under "Edit details".'
    )
    assert line(auth_client, new_id, "Expected yearly dividends") == "S$ 3,600.00"
    save(auth_client, new_id, "0.36")
    assert stored(portfolio, new_id) == (Decimal("0.36"), today())
    assert split_sentence(auth_client, new_id) == ""


def test_an_undated_figure_can_be_confirmed_as_per_new_unit(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    new_id = held(portfolio, manual="0.36")
    split(portfolio, new_id, "10")
    assert PER_NEW_UNIT_LABEL in form_text(auth_client, new_id)
    save(auth_client, new_id, "0.36", **PER_NEW_UNIT)
    assert stored(portfolio, new_id) == (Decimal("0.36"), today())
    assert split_sentence(auth_client, new_id) == ""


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
