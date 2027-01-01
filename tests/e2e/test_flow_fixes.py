"""Faults found in review of the entry flow, seen from a browser."""

from typing import Any

import pytest
from playwright.sync_api import Browser, Locator, Page, Route, expect
from tests.e2e.conftest import DESKTOP, NARROW, PHONE, Site, log_in, pages
from tests.e2e.test_flows import fill_buy

pytestmark = pytest.mark.e2e

CHOSEN = "e => e.selectedOptions[0].dataset.name || ''"


def settle(page: Page) -> None:
    """Long enough for the preview to be asked for and shown."""
    page.wait_for_timeout(400)
    page.wait_for_load_state("networkidle")


@pytest.mark.parametrize("scripts", [True, False], ids=["script", "no script"])
def test_double_click_on_save_adds_one_row(
    browser: Browser, browser_context_args: dict[str, Any], site: Site, scripts: bool
) -> None:
    """With the script the button stops it; without, the server does."""
    context = browser.new_context(**browser_context_args, java_script_enabled=scripts)
    page = context.new_page()
    log_in(page, site)
    before = site.transaction_count()
    fill_buy(page, site)
    page.get_by_role("button", name="Save").dblclick()
    expect(page.get_by_role("status")).to_contain_text("Added Buy 7 Orchid Bank")
    expect(page.get_by_role("button", name="Undo")).to_be_visible()
    assert site.transaction_count() == before + 1
    context.close()


def test_save_cannot_be_pressed_once_the_form_is_sent(page: Page, site: Site) -> None:
    log_in(page, site)
    fill_buy(page, site)
    # Nothing can be asked of a page that is on its way out, so it leaves a note
    # as it goes; this runs after the form's own listener.
    page.evaluate(
        "window.addEventListener('submit', event => sessionStorage.setItem("
        "'disabled', event.target.querySelector('[type=submit]').disabled))"
    )
    page.get_by_role("button", name="Save").click()
    expect(page.get_by_role("status")).to_contain_text("Added Buy 7 Orchid Bank")
    assert page.evaluate("sessionStorage.getItem('disabled')") == "true"


def instrument_box(page: Page, site: Site, instrument: str = "") -> Locator:
    chosen = site.instrument_id("SGD", instrument) if instrument else ""
    page.goto(f"{site.url}/transactions/new?instrument={chosen}")
    return page.get_by_role("combobox", name="Instrument")


def test_enter_with_nothing_highlighted_chooses_nothing(page: Page, site: Site) -> None:
    log_in(page, site)
    box = instrument_box(page, site)
    box.focus()
    page.keyboard.type("co")
    expect(page.get_by_role("option").first).to_contain_text("Cobalt Cloud")
    page.keyboard.press("Enter")
    settle(page)
    assert page.eval_on_selector("#instrument_id", CHOSEN) == ""
    expect(box).to_have_value("co")
    expect(page).to_have_url(f"{site.url}/transactions/new?instrument=")


def test_a_chosen_instrument_stays_until_another_is_picked(
    page: Page, site: Site
) -> None:
    log_in(page, site)
    box = instrument_box(page, site, "Orchid Bank")
    box.focus()
    expect(page.get_by_role("option").nth(1)).to_be_visible()
    page.keyboard.press("Enter")
    assert page.eval_on_selector("#instrument_id", CHOSEN) == "Orchid Bank"

    page.keyboard.type("co")
    expect(page.get_by_role("option").first).to_contain_text("Cobalt Cloud")
    page.keyboard.press("Enter")
    assert page.eval_on_selector("#instrument_id", CHOSEN) == "Orchid Bank"
    page.locator("#units").focus()  # leaves the box without picking
    expect(box).to_have_value("Orchid Bank")
    assert page.eval_on_selector("#instrument_id", CHOSEN) == "Orchid Bank"

    box.focus()
    page.keyboard.type("co")
    page.get_by_role("option", name="Cobalt Cloud").click()
    expect(box).to_have_value("Cobalt Cloud")
    assert page.eval_on_selector("#instrument_id", CHOSEN) == "Cobalt Cloud"


def test_an_answer_to_an_older_query_is_ignored(page: Page, site: Site) -> None:
    log_in(page, site)
    held: list[Route] = []
    page.route(
        "**/api/instruments?q=co",
        lambda route: held.append(route),
    )
    box = instrument_box(page, site)
    box.fill("co")
    page.wait_for_timeout(100)
    box.fill("orchid")
    options = page.get_by_role("option")
    expect(options.first).to_contain_text("Orchid Bank")
    assert held, "the first query was not held back"
    held[0].continue_()
    settle(page)
    expect(options.first).to_contain_text("Orchid Bank")


def choose_dividend(page: Page, site: Site, instrument: str) -> Locator:
    instrument_box(page, site, instrument)
    page.get_by_text("Div", exact=True).click()
    return page.locator("#units")


def test_dividend_units_are_not_refilled_while_being_retyped(
    page: Page, site: Site
) -> None:
    log_in(page, site)
    units = choose_dividend(page, site, "Orchid Bank")
    expect(units).not_to_have_value("")
    units.click()
    page.keyboard.press("Control+A")
    page.keyboard.press("Backspace")
    settle(page)
    expect(units).to_have_value("")
    page.keyboard.type("80")
    settle(page)
    expect(units).to_have_value("80")

    # Nor after the field is emptied and left.
    units.fill("")
    page.locator("#price").fill("0.5")
    settle(page)
    expect(units).to_have_value("")

    # Another instrument starts afresh.
    box = page.get_by_role("combobox", name="Instrument")
    box.fill("Kestrel")
    page.get_by_role("option", name="Kestrel Engineering").click()
    expect(units).not_to_have_value("")


def test_a_focused_field_is_not_filled_in(page: Page, site: Site) -> None:
    log_in(page, site)
    held: list[Route] = []
    instrument_box(page, site, "Orchid Bank")
    settle(page)
    holding = True
    page.route(
        "**/api/transactions/preview",
        lambda route: held.append(route) if holding else route.continue_(),
    )
    page.get_by_text("Div", exact=True).click()
    page.wait_for_timeout(400)
    units = page.locator("#units")
    units.focus()
    assert held
    holding = False
    for route in held:
        route.continue_()
    settle(page)
    expect(units).to_have_value("")


# The lowest edge of anything in the page's content, and the top of what floats
# over it, with the page scrolled as far as it goes.
_CLEARANCE = """
() => {
  window.scrollTo(0, document.documentElement.scrollHeight);
  const shown = (el) => el.checkVisibility({ checkVisibilityCSS: true });
  const bottoms = Array.from(document.querySelectorAll("main *"))
    .filter(shown)
    .map((el) => el.getBoundingClientRect().bottom);
  const tops = Array.from(document.querySelectorAll("#add-transaction, .bottom-nav"))
    .filter(shown)
    .map((el) => el.getBoundingClientRect().top);
  return { content: Math.max(...bottoms), floating: Math.min(...tops) };
}
"""


@pytest.mark.parametrize(
    "size", [PHONE, NARROW, DESKTOP], ids=["phone", "narrow", "desktop"]
)
def test_the_end_of_a_page_scrolls_clear_of_what_floats_over_it(
    page: Page, site: Site, size: dict[str, int]
) -> None:
    log_in(page, site)
    page.set_viewport_size({"width": size["width"], "height": size["height"]})
    for path in pages(site):
        page.goto(site.url + path)
        page.wait_for_load_state("networkidle")
        found = page.evaluate(_CLEARANCE)
        assert found["content"] <= found["floating"], f"{path}: {found}"
