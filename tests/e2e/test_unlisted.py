"""Recording what is not listed, on a phone. All names and figures invented."""

from contextlib import closing

import pytest
from playwright.sync_api import Browser, Page, expect
from tests.e2e.conftest import NARROW, Site, log_in

from repository import instruments, other_assets
from setup.db import connect

BOX = "Not listed on an exchange"
WARNING = "The ticker ORCB.DEMO and its feed prices will be removed."
ENTER = "Enter the price to use from now on."
TYPED = "The price you have typed will be used."


def _watch(page: Page) -> list[str]:
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on(
        "console",
        lambda m: errors.append(m.text) if m.type == "error" else None,
    )
    return errors


def _fits(page: Page) -> None:
    page.wait_for_load_state("load")
    assert page.evaluate(
        "document.documentElement.scrollWidth <= document.documentElement.clientWidth"
    )


def test_an_unlisted_instrument_and_a_property_on_a_phone(
    page: Page, site: Site
) -> None:
    site.holdings_only()
    page.set_viewport_size(NARROW)
    log_in(page, site)
    errors = _watch(page)

    page.goto(f"{site.url}/instruments/new?market=SGD")
    page.get_by_label("Name").fill("Quiet Savings Note")
    ticker = page.get_by_label("Ticker")
    ticker.fill("QSN.DEMO")
    box = page.get_by_label(BOX)
    assert page.locator(".check-line").first.bounding_box()["height"] >= 44  # type: ignore[index]
    box.check()
    expect(ticker).to_be_hidden()
    expect(ticker).to_be_disabled()
    price = page.get_by_label("Manual price")
    expect(price).to_have_attribute("aria-required", "true")
    expect(page.get_by_text("Only you change it.")).to_be_visible()
    expect(page.get_by_text("Leave blank to rely on the feed.")).to_be_hidden()
    _fits(page)
    page.get_by_role("button", name="Save instrument").click()
    expect(page.get_by_text("Enter a price, since this has no ticker.")).to_be_visible()
    _fits(page)
    price.fill("1.05")
    with page.expect_request(lambda r: r.method == "POST") as sent:
        page.get_by_role("button", name="Save instrument").click()
    assert "ticker=" not in (sent.value.post_data or "")
    expect(page.get_by_role("heading", name="Quiet Savings Note")).to_be_visible()
    expect(page.locator(".aside .tag")).to_have_text("unlisted")
    expect(page.locator(".price-in-use")).to_contain_text(
        "This is not listed, so the price feed is not asked."
    )
    _fits(page)

    page.goto(f"{site.url}/other-assets/funds/new")
    expect(page.get_by_label("Type")).to_have_value("fund")
    page.get_by_label("Name").fill("Flat at Bay Road")
    page.get_by_label("Type").select_option("property")
    page.get_by_label("Cost").fill("400,000")
    page.get_by_label("Current value").fill("450,000")
    _fits(page)
    page.get_by_role("button", name="Save holding").click()
    expect(page.get_by_role("heading", name="Property")).to_be_visible()
    _fits(page)
    page.goto(f"{site.url}/")
    expect(page.get_by_role("heading", name="Everything together")).to_be_visible()
    _fits(page)

    with closing(connect(site.database)) as conn:
        note = instruments.find_by_name(conn, "SGD", "Quiet Savings Note")
        [flat] = other_assets.funds(conn)
    assert note
    assert (note.unlisted, note.ticker) == (True, None)
    assert flat.kind == "property"
    assert errors == []


@pytest.mark.parametrize("scripts", [True, False])
def test_ticking_and_unticking_a_listed_one(
    browser: Browser, site: Site, scripts: bool
) -> None:
    context = browser.new_context(java_script_enabled=scripts, viewport=NARROW)
    page = context.new_page()
    log_in(page, site)
    number = site.instrument_id("SGD", "Orchid Bank")
    page.goto(f"{site.url}/instruments/{number}")
    page.get_by_text("Edit details").click()
    box = page.get_by_label(BOX)
    ticker = page.get_by_label("Ticker")
    expect(page.get_by_text(WARNING)).to_be_hidden()
    box.check()
    expect(ticker).to_be_hidden()
    expect(page.get_by_text(WARNING)).to_be_visible()
    _fits(page)
    box.uncheck()
    expect(ticker).to_be_visible()
    expect(ticker).to_have_value("ORCB.DEMO")
    expect(page.get_by_text(WARNING)).to_be_hidden()

    box.check()
    price = page.get_by_label("Manual price (S$)")
    if scripts:
        said = page.locator(".warning.unlisted-only")
        price.fill("")
        expect(said).to_have_text(f"{WARNING} {ENTER}", use_inner_text=True)
        price.fill("40")
        expect(said).to_have_text(f"{WARNING} {TYPED}", use_inner_text=True)
    price.fill("40")
    page.get_by_role("button", name="Save details").click()
    expect(page.get_by_text("Details saved.")).to_be_visible()
    with closing(connect(site.database)) as conn:
        saved = instruments.get(conn, number)
    assert saved
    assert (saved.unlisted, saved.ticker) == (True, None)
    context.close()


@pytest.mark.parametrize("scripts", [True, False])
def test_ticking_once_a_ticker_has_been_looked_up_saves_without_it(
    browser: Browser, site: Site, scripts: bool
) -> None:
    """The panel asks for a tick before it saves; not listed, none is wanted."""
    context = browser.new_context(java_script_enabled=scripts, viewport=NARROW)
    page = context.new_page()
    log_in(page, site)
    page.goto(f"{site.url}/instruments/new?market=SGD")
    page.get_by_label("Name").fill("Quiet Savings Note")
    # A ticker the demo's feed knows, priced in US dollars: "Use it anyway".
    page.get_by_label("Ticker").fill("NWTK.DEMO")
    page.get_by_role("button", name="Save instrument").click()
    expect(page.get_by_label("Use it anyway")).to_be_visible()
    page.get_by_label(BOX).check()
    expect(page.get_by_label("Use it anyway")).to_be_hidden()
    page.get_by_label("Manual price").fill("1.05")
    page.get_by_role("button", name="Save instrument").click()
    expect(page.get_by_text("Instrument added.")).to_be_visible()
    context.close()
