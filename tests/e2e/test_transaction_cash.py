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
    site.holdings_only()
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
    says(
        "This records S$ 1,250.00 of new money into cash and the same out for "
        "this buy. Your cash balance stays the same."
    )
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
    # The money goes in before it is spent.
    assert _cash(site) == [("Inflow", "1250.00"), ("Outflow", "1250.00")]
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
    site.holdings_only()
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


def test_the_rates_date_and_a_trade_that_comes_to_nothing(
    page: Page, site: Site
) -> None:
    page.set_viewport_size(NARROW)
    log_in(page, site)
    cobalt = site.instrument_id("USD", "Cobalt Cloud")
    page.goto(f"{site.url}/transactions/new?instrument={cobalt}")
    rate = page.get_by_label("Exchange rate to S$")
    note = page.locator('[data-p="rate_note"]')
    warning = page.get_by_text("This rate is not from the trade's date.")
    expect(note).to_contain_text("Latest rate on file, from ")
    expect(warning).to_be_hidden()
    today = page.locator("#date").input_value()
    page.locator("#date").fill("2020-01-02")
    expect(warning).to_be_visible()
    _no_sideways_scroll(page)
    # Overtyped, it is no longer the rate the line speaks of.
    rate.fill("1.42")
    expect(note).to_be_hidden()
    rate.fill("1.3")
    expect(warning).to_be_visible()
    page.locator("#date").fill(today)
    expect(warning).to_be_hidden()

    # Another currency chosen brings its own line, and coming back the first.
    instrument = page.get_by_role("combobox", name="Instrument")
    instrument.fill("Orchid")
    page.get_by_role("option", name="Orchid Bank").first.click()
    expect(note).to_be_hidden()
    instrument.fill("Cobalt")
    page.get_by_role("option", name="Cobalt Cloud").first.click()
    expect(note).to_contain_text("Latest rate on file, from ")

    nothing = page.get_by_text(
        "Nothing is recorded in the cash ledger: this trade nets to S$ 0.00."
    )
    instrument.fill("Orchid")
    page.get_by_role("option", name="Orchid Bank").first.click()
    page.get_by_text("Sell", exact=True).click()
    page.locator("#units").fill("1")
    page.locator("#price").fill("5")
    page.locator("#fees").fill("5")
    expect(nothing).to_be_visible()
    page.locator("#fees").fill("7")
    expect(nothing).to_be_hidden()
    expect(page.locator('[data-p="cash_row"]')).to_have_text(
        "This records S$ 2.00 out of cash.", use_inner_text=True
    )


@pytest.mark.parametrize("width", [360, 1280])
def test_without_script_the_rate_shows_for_a_foreign_instrument(
    browser: Browser, site: Site, width: int
) -> None:
    site.holdings_only()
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
        page.get_by_text("Check the exchange rate, then save again.")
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
