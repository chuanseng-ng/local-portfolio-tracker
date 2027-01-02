"""The transaction form's cash ledger box in a browser."""

from contextlib import closing

import pytest
from playwright.sync_api import Browser, Page, expect
from tests.conftest import PASSWORD, USERNAME
from tests.e2e.conftest import NARROW, Site, log_in

from repository import instruments
from setup.db import connect


def _no_sideways_scroll(page: Page) -> None:
    assert page.evaluate(
        "document.documentElement.scrollWidth <= document.documentElement.clientWidth"
    )


def _cash(site: Site) -> list[tuple[str, str]]:
    with closing(connect(site.database)) as conn:
        found = conn.execute("SELECT flow, amount FROM cash_entries ORDER BY id")
        return [(row[0], row[1]) for row in found]


def test_a_foreign_buy_with_new_money_on_a_phone(page: Page, site: Site) -> None:
    page.set_viewport_size(NARROW)
    log_in(page, site)
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on(
        "console",
        lambda m: errors.append(m.text) if m.type == "error" else None,
    )
    page.goto(f"{site.url}/transactions/new")
    rate = page.get_by_label("Exchange rate to S$")
    expect(rate).to_be_hidden()  # nothing is chosen yet

    instrument = page.get_by_role("combobox", name="Instrument")
    instrument.click()
    page.get_by_role("option", name="Cobalt Cloud").click()
    expect(rate).to_have_value("1.3")
    page.locator("#units").fill("10")
    page.locator("#price").fill("100")
    line = page.locator('[data-p="cash_row"]')

    def says(words: str) -> None:
        # As read: the words of a direction not taken are hidden.
        expect(line).to_have_text(words, use_inner_text=True)

    says("This records S$ 1,300.00 out of cash.")
    rate.fill("1.25")
    says("This records S$ 1,250.00 out of cash.")
    page.get_by_label("Paid with new money").check()
    says("This records S$ 1,250.00 into cash and S$ 1,250.00 out of cash.")
    rate.fill("")
    expect(line).to_be_hidden()
    rate.fill("1.25")
    _no_sideways_scroll(page)

    # A split moves no cash, and another currency has its own rate.
    page.get_by_text("Split", exact=True).click()
    expect(rate).to_be_hidden()
    expect(page.get_by_label("Also record in the cash ledger")).to_be_hidden()
    page.get_by_text("Sell", exact=True).click()
    expect(page.get_by_label("Paid with new money")).to_be_hidden()
    page.get_by_text("Buy", exact=True).click()

    page.get_by_role("button", name="Save buy").click()
    expect(page.get_by_text("Buy saved.")).to_be_visible()
    assert _cash(site) == [("Outflow", "1250.00"), ("Inflow", "1250.00")]
    assert errors == []


def test_the_rate_follows_the_instrument(page: Page, site: Site) -> None:
    log_in(page, site)
    cobalt = site.instrument_id("USD", "Cobalt Cloud")
    page.goto(f"{site.url}/transactions/new?instrument={cobalt}")
    rate = page.get_by_label("Exchange rate to S$")
    expect(rate).to_have_value("1.3")
    instrument = page.get_by_role("combobox", name="Instrument")
    instrument.fill("Orchid")
    page.get_by_role("option", name="Orchid Bank").first.click()
    expect(rate).to_be_hidden()
    instrument.fill("Cobalt")
    page.get_by_role("option", name="Cobalt Cloud").first.click()
    expect(rate).to_have_value("1.3")


def test_the_refusal_for_a_missing_rate_stays_on_the_page(
    page: Page, site: Site
) -> None:
    with closing(connect(site.database)) as conn:
        lotus = instruments.create(
            conn, name="Lotus Foundry", market_code="TWD", category="Growth"
        )
        conn.commit()
    log_in(page, site)
    page.goto(f"{site.url}/transactions/new?instrument={lotus}")
    page.locator("#units").fill("1")
    page.locator("#price").fill("10")
    page.get_by_role("button", name="Save buy").click()
    said = page.get_by_text("Enter the exchange rate, or untick the cash ledger box.")
    rate = page.get_by_label("Exchange rate to S$")
    expect(said).to_be_visible()
    expect(rate).to_be_focused()
    # The script's first preview has come and gone, and it is still there.
    expect(page.locator('[data-p="total"]')).to_have_text("NT$ 10.00")
    expect(said).to_be_visible()
    page.get_by_label("Also record in the cash ledger").uncheck()
    expect(said).to_be_hidden()
    assert _cash(site) == []


@pytest.mark.parametrize("width", [360, 1280])
def test_without_script_the_rate_shows_for_a_foreign_instrument(
    browser: Browser, site: Site, width: int
) -> None:
    context = browser.new_context(
        java_script_enabled=False, viewport={"width": width, "height": 800}
    )
    page = context.new_page()
    page.goto(f"{site.url}/login")
    page.get_by_label("Username").fill(USERNAME)
    page.get_by_label("Password").fill(PASSWORD)
    page.get_by_role("button", name="Log in").click()
    page.goto(f"{site.url}/transactions/new")
    rate = page.get_by_label("Exchange rate to S$")
    expect(rate).to_be_hidden()
    chosen = page.get_by_label("Instrument", exact=True)
    chosen.select_option(str(site.instrument_id("USD", "Cobalt Cloud")))
    expect(rate).to_be_visible()
    page.locator("#units").fill("1")
    page.locator("#price").fill("10")
    page.get_by_role("button", name="Save buy").click()
    expect(
        page.get_by_text("Enter the exchange rate, or untick the cash ledger box.")
    ).to_be_visible()
    expect(rate).to_have_value("1.3")
    page.get_by_role("button", name="Save buy").click()
    expect(page.get_by_text("Buy saved.")).to_be_visible()
    assert _cash(site) == [("Outflow", "13.00")]
    chosen_page = f"{site.url}/transactions/new"
    page.goto(chosen_page)
    chosen.select_option(str(site.instrument_id("SGD", "Orchid Bank")))
    expect(rate).to_be_hidden()
    context.close()
