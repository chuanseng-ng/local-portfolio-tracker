"""Adding an instrument on a phone, against demo data and its stand-in feed."""

import pytest
from playwright.sync_api import Browser, ConsoleMessage, Page, expect
from tests.e2e.conftest import NARROW, Site, log_in
from tests.e2e.test_layout import low_contrast, width_of

pytestmark = pytest.mark.e2e


def fill(page: Page, name: str, ticker: str) -> None:
    page.get_by_label("Name").fill(name)
    page.get_by_label("Ticker").fill(ticker)


def watch(page: Page) -> list[str]:
    errors: list[str] = []

    def note(message: ConsoleMessage) -> None:
        if message.type in ("error", "warning"):
            errors.append(message.text)

    page.on("console", note)
    page.on("pageerror", lambda error: errors.append(str(error)))
    return errors


def tall_enough(page: Page, selector: str) -> None:
    box = page.locator(selector).bounding_box()
    assert box
    assert box["height"] >= 43.9, selector
    assert box["width"] >= 43.9, selector


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_adding_an_instrument_with_a_ticker(page: Page, site: Site, theme: str) -> None:
    errors = watch(page)
    page.emulate_media(color_scheme="dark" if theme == "dark" else "light")
    page.set_viewport_size(NARROW)
    log_in(page, site)
    page.goto(f"{site.url}/holdings/SGD")
    page.get_by_role("link", name="Add instrument").click()
    fill(page, "Heron Foods", "orcb.demo")
    page.get_by_role("button", name="Save instrument").click()

    panel = page.locator(".ticker-check")
    expect(panel).to_contain_text("ORCB.DEMO: Orchid Bank, SGD, last S$ 41.20.")
    expect(panel).to_be_focused()
    expect(panel).to_be_in_viewport()
    assert width_of(page) <= NARROW["width"]
    assert low_contrast(page) == []

    page.get_by_role("button", name="Save with this ticker").click()
    expect(page.get_by_role("status")).to_have_text("Instrument added.")
    expect(page.get_by_role("heading", level=1)).to_have_text("Heron Foods")
    assert errors == []


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_an_unknown_ticker_and_another_currency(
    page: Page, site: Site, theme: str
) -> None:
    errors = watch(page)
    page.emulate_media(color_scheme="dark" if theme == "dark" else "light")
    page.set_viewport_size(NARROW)
    log_in(page, site)
    page.goto(f"{site.url}/instruments/new?market=SGD")
    fill(page, "Heron Foods", "XYZ")
    page.get_by_role("button", name="Save instrument").click()
    expect(page.get_by_text("No instrument was found for XYZ.")).to_be_visible()
    expect(page.get_by_label("Ticker")).to_be_focused()
    assert width_of(page) <= NARROW["width"]
    assert low_contrast(page) == []

    page.get_by_label("Ticker").fill("NWTK.DEMO")
    page.get_by_role("button", name="Save instrument").click()
    expect(page.locator(".ticker-check")).to_contain_text(
        "This ticker trades in USD, but SGD holdings are in SGD."
    )
    tall_enough(page, ".ticker-check .check-line")
    assert width_of(page) <= NARROW["width"]
    assert low_contrast(page) == []
    # The box is required: the browser holds the form back until it is ticked.
    page.get_by_role("button", name="Save with this ticker").click()
    expect(page.get_by_role("heading", level=1)).to_have_text("Add instrument")
    page.get_by_text("Use it anyway").click()
    page.get_by_role("button", name="Save with this ticker").click()
    expect(page.get_by_role("status")).to_have_text("Instrument added.")
    expect(page.locator(".tag", has_text="converted from USD")).to_be_visible()
    assert width_of(page) <= NARROW["width"]
    assert errors == []


def test_a_long_found_name_does_not_widen_the_page(page: Page, site: Site) -> None:
    page.set_viewport_size(NARROW)
    log_in(page, site)
    page.goto(f"{site.url}/instruments/new?market=SGD")
    fill(page, "N" * 200, "ORCB.DEMO")
    page.get_by_role("button", name="Save instrument").click()
    # Measured once the answer is in, its stylesheets included.
    confirm = page.get_by_role("button", name="Save with this ticker")
    expect(confirm).to_be_visible()
    page.wait_for_load_state()
    assert width_of(page) <= NARROW["width"]
    confirm.click()
    expect(page.get_by_role("status")).to_have_text("Instrument added.")
    assert width_of(page) <= NARROW["width"]


def test_it_works_without_javascript(browser: Browser, site: Site) -> None:
    context = browser.new_context(java_script_enabled=False, viewport=NARROW)
    page = context.new_page()
    log_in(page, site)
    page.goto(f"{site.url}/transactions/new")
    page.get_by_role("link", name="Not listed? Add an instrument").click()
    fill(page, "Heron Foods", "ORCB.DEMO")
    page.get_by_role("button", name="Save instrument").click()
    page.get_by_role("button", name="Save with this ticker").click()
    expect(page.locator("#instrument_id option:checked")).to_contain_text("Heron Foods")
    context.close()
