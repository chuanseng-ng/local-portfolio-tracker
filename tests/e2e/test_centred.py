"""On a wide screen the page sits in the middle, not against the left."""

import pytest
from playwright.sync_api import Page
from tests.e2e.conftest import Site, log_in

pytestmark = pytest.mark.e2e

_MARGINS = """
(selector) => {
    const box = document.querySelector(selector).getBoundingClientRect();
    return [box.left, document.documentElement.clientWidth - box.right];
}
"""


def _margins(page: Page, selector: str) -> tuple[float, float]:
    left, right = page.evaluate(_MARGINS, selector)
    return left, right


def test_the_login_card_is_in_the_middle(page: Page, site: Site) -> None:
    page.set_viewport_size({"width": 1920, "height": 900})
    page.goto(f"{site.url}/login")
    page.wait_for_load_state("networkidle")

    left, right = _margins(page, ".sheet-small")
    assert left > 300
    assert abs(left - right) <= 1


@pytest.mark.parametrize("path", ["/", "/transactions/new", "/cash", "/export/restore"])
def test_the_page_and_masthead_are_in_the_middle(
    page: Page, site: Site, path: str
) -> None:
    log_in(page, site)
    page.set_viewport_size({"width": 1920, "height": 900})
    page.goto(f"{site.url}{path}")
    page.wait_for_load_state("networkidle")

    for selector in ("main.page", ".masthead-row"):
        left, right = _margins(page, selector)
        assert left > 300
        assert abs(left - right) <= 1


def _narrow_pages(site: Site) -> list[str]:
    """Pages whose column is narrower than the page is elsewhere."""
    orchid = site.instrument_id("SGD", "Orchid Bank")
    return [
        "/transactions/new",
        "/transactions/1/edit",  # with the delete box under the note
        "/instruments/new?market=SGD",
        f"/instruments/{orchid}/expire",
        "/cash/new",
        "/other-assets/funds/new",
        "/other-assets/balances/new",
        "/export",
        "/export/restore",
        "/import",
        "/markets",
        "/markets/new",
        "/markets/TWD/remove",
    ]


@pytest.mark.parametrize("width", [1440, 1920, 2560])
def test_a_narrow_column_is_in_the_middle(page: Page, site: Site, width: int) -> None:
    log_in(page, site)
    page.set_viewport_size({"width": width, "height": 900})
    for path in _narrow_pages(site):
        page.goto(f"{site.url}{path}")
        page.wait_for_load_state("networkidle")

        sheets = page.locator("main > .sheet")
        assert sheets.count(), path
        for sheet in sheets.all():
            box = sheet.bounding_box()
            assert box, path
            left, right = box["x"], width - box["x"] - box["width"]
            assert abs(left - right) <= 1, path
        # The way back stays in line with the sheet under it.
        back = page.locator("main > .back-link")
        if back.count():
            link = back.bounding_box()
            first = sheets.first.bounding_box()
            assert link, path
            assert first, path
            assert abs(link["x"] - first["x"]) <= 1, path


def test_a_phone_keeps_its_narrow_column_full_width(page: Page, site: Site) -> None:
    log_in(page, site)
    page.set_viewport_size({"width": 390, "height": 844})
    for path in _narrow_pages(site):
        page.goto(f"{site.url}{path}")
        page.wait_for_load_state("networkidle")

        left, right = _margins(page, "main > .sheet")
        assert (left, right) == (8, 8), path


def test_a_phone_keeps_its_full_width(page: Page, site: Site) -> None:
    log_in(page, site)
    page.set_viewport_size({"width": 360, "height": 740})
    page.goto(f"{site.url}/")
    page.wait_for_load_state("networkidle")

    left, right = _margins(page, "main.page")
    assert left == 0
    assert right == 0
    assert page.evaluate("document.documentElement.scrollWidth") == 360
