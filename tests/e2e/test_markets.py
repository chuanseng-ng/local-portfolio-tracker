"""The Markets page in a browser, wide and narrow."""

import pytest
from playwright.sync_api import Page, ViewportSize, expect
from tests.e2e.conftest import DESKTOP, NARROW, Site, log_in

pytestmark = pytest.mark.e2e

_OVERFLOW = (
    "() => document.documentElement.scrollWidth - document.documentElement.clientWidth"
)
_MARGINS = """
() => {
    const box = document.querySelector("main .sheet").getBoundingClientRect();
    return [box.left, document.documentElement.clientWidth - box.right];
}
"""


def add_market(page: Page, site: Site, name: str, currency: str) -> None:
    page.goto(f"{site.url}/markets")
    page.get_by_role("link", name="Add a market").click()
    page.get_by_label("Name").fill(name)
    page.get_by_label("Currency").fill(currency)
    page.get_by_role("button", name="Save market").click()
    expect(page.get_by_text(f"{name} added.")).to_be_visible()


@pytest.mark.parametrize("size", [DESKTOP, NARROW], ids=["1280", "360"])
def test_add_order_hide_and_remove_a_market(
    page: Page, site: Site, size: ViewportSize
) -> None:
    log_in(page, site)
    page.set_viewport_size(size)
    # The longest name there can be, so that the pages are tried with it.
    add_market(page, site, "Hong Kong HK", "HKD")

    rows = page.locator(".manage-list > li")
    expect(rows).to_have_count(5)
    expect(rows.last).to_contain_text("HKD · HK$")
    for path in ("/markets", "/markets/new", "/", "/holdings/SGD", "/yearly"):
        page.goto(f"{site.url}{path}")
        page.wait_for_load_state("networkidle")
        assert page.evaluate(_OVERFLOW) <= 0, path
    page.goto(f"{site.url}/markets")
    left, right = page.evaluate(_MARGINS)
    assert abs(left - right) <= 1
    for control in page.locator(".manage-actions .btn").all():
        box = control.bounding_box()
        assert box
        assert box["height"] >= 44

    page.get_by_role("button", name="Move up Hong Kong HK").click()
    expect(rows.nth(3)).to_contain_text("Hong Kong HK")
    page.get_by_role("button", name="Hide Hong Kong HK").click()
    expect(rows.nth(3).locator(".tag")).to_have_text("hidden")
    page.get_by_role("button", name="Show Hong Kong HK").click()
    expect(rows.nth(3).locator(".tag")).to_have_count(0)

    page.get_by_role("link", name="Remove Hong Kong HK").click()
    expect(page.get_by_role("heading", name="Remove Hong Kong HK?")).to_be_visible()
    page.get_by_role("button", name="Remove market").click()
    expect(rows).to_have_count(4)


def test_a_market_with_records_says_why_it_stays(page: Page, site: Site) -> None:
    log_in(page, site)
    page.goto(f"{site.url}/markets")

    page.get_by_role("button", name="Hide USD").click()
    expect(page.get_by_role("alert")).to_contain_text("so it cannot be hidden")
    page.get_by_role("link", name="Remove USD").click()
    expect(page.get_by_role("alert")).to_contain_text("Hide it instead.")
    expect(page.get_by_role("button", name="Remove market")).to_have_count(0)


def test_a_market_is_added_with_the_keyboard(page: Page, site: Site) -> None:
    log_in(page, site)
    page.goto(f"{site.url}/markets/new")

    page.get_by_label("Name").focus()
    page.keyboard.type("Tokyo")
    page.keyboard.press("Tab")
    page.keyboard.type("jpy")
    page.keyboard.press("Enter")

    expect(page.get_by_text("Tokyo added.")).to_be_visible()
    expect(page.locator(".manage-list > li").last).to_contain_text("JPY · ¥")
