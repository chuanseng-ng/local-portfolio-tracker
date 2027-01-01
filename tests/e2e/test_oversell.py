"""A sale of more than is held cannot be sent from the form."""

import re
from contextlib import closing
from typing import Any

import pytest
from playwright.sync_api import Locator, Page, Route, expect
from tests.e2e.conftest import NARROW, Site, log_in
from tests.e2e.test_layout import width_of

from domain.ledger import compute_position
from repository import transactions
from setup.db import connect
from setup.money import fmt_units

pytestmark = pytest.mark.e2e

WARNING = re.compile(r"You hold [\d,.]+ on this date\. You cannot sell 999,999\.")


def held_of(site: Site, instrument_id: int) -> str:
    with closing(connect(site.database)) as conn:
        history = transactions.list_for_instrument(conn, instrument_id)
    return fmt_units(compute_position(history).units)


def sale_of(page: Page, site: Site, units: str) -> int:
    orchid = site.instrument_id("SGD", "Orchid Bank")
    page.goto(f"{site.url}/transactions/new?instrument={orchid}")
    page.get_by_text("Sell", exact=True).click()
    page.locator("#units").fill(units)
    return orchid


def save_button(page: Page) -> Locator:
    return page.locator("#txn-form button[type=submit]")


def expect_blocked(page: Page) -> None:
    expect(save_button(page)).to_be_disabled()
    expect(save_button(page)).to_have_attribute("aria-disabled", "true")


def expect_open(page: Page) -> None:
    expect(save_button(page)).to_be_enabled()
    expect(save_button(page)).not_to_have_attribute("aria-disabled", "true")


def test_the_form_warns_and_will_not_save_until_the_figure_is_held(
    page: Page, site: Site
) -> None:
    page.set_viewport_size(NARROW)
    log_in(page, site)
    orchid = sale_of(page, site, "999999")
    # No price yet: the warning does not wait for the rest of the form.
    warning = page.locator("#units-live")
    expect(warning).to_have_text(WARNING)
    expect(warning).to_contain_text(f"You hold {held_of(site, orchid)} on this date.")
    expect_blocked(page)
    assert width_of(page) <= NARROW["width"]

    page.locator("#units").fill("1")
    expect(warning).to_be_hidden()
    expect_open(page)

    page.locator("#units").fill("999999")
    expect_blocked(page)
    page.get_by_text("Buy", exact=True).click()
    expect_open(page)
    page.get_by_text("Sell", exact=True).click()
    expect_blocked(page)
    page.get_by_role("button", name="Sell all").click()
    expect_open(page)


def test_the_date_chosen_decides_what_is_held(page: Page, site: Site) -> None:
    log_in(page, site)
    sale_of(page, site, "1")
    expect_open(page)
    page.get_by_label("Date").fill("1990-01-01")
    expect(page.locator("#units-live")).to_have_text(
        "You hold 0 on this date. You cannot sell 1."
    )
    expect_blocked(page)


def test_without_javascript_the_form_is_sent_and_refused(
    browser: Any, site: Site
) -> None:
    context = browser.new_context(java_script_enabled=False, viewport=NARROW)
    page = context.new_page()
    log_in(page, site)
    before = site.transaction_count()
    sale_of(page, site, "999999")
    page.locator("#price").fill("1")
    expect(save_button(page)).to_be_enabled()
    save_button(page).click()
    expect(page.locator("#units-error")).to_have_text(WARNING)
    assert site.transaction_count() == before
    context.close()


@pytest.mark.parametrize("trouble", ["no answer", "refused"])
def test_a_preview_that_fails_releases_the_save_button(
    page: Page, site: Site, trouble: str
) -> None:
    log_in(page, site)
    sale_of(page, site, "999999")
    warning = page.locator("#units-live")
    expect(warning).to_have_text(WARNING)
    expect_blocked(page)

    held_back: list[Route] = []

    def stall(route: Route) -> None:
        held_back.append(route)  # never answered

    def fail(route: Route) -> None:
        route.abort()

    page.route("**/preview", stall if trouble == "no answer" else fail)
    page.locator("#units").fill("888888")
    # The server still refuses an oversale; the form must not be stuck.
    expect(save_button(page)).to_be_enabled(timeout=10_000)
    expect_open(page)
    expect(warning).to_be_hidden()
    expect(page.locator("#units")).not_to_have_attribute("aria-invalid", "true")
    expect(page.locator("#units")).not_to_have_class(re.compile("is-invalid"))


def test_a_page_brought_back_with_an_oversale_is_blocked(
    page: Page, site: Site
) -> None:
    log_in(page, site)
    orchid = sale_of(page, site, "1")
    with closing(connect(site.database)) as conn:
        bought = next(
            t for t in transactions.list_for_instrument(conn, orchid) if t.type == "Buy"
        )
    page.goto(f"{site.url}/transactions/{bought.id}/edit")
    page.get_by_text("Sell", exact=True).click()
    page.locator("#units").fill("999999")
    expect(page.locator("#units-live")).to_contain_text("You cannot sell 999,999.")
    expect_blocked(page)
