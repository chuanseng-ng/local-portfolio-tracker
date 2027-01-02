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


def test_a_phone_keeps_its_full_width(page: Page, site: Site) -> None:
    log_in(page, site)
    page.set_viewport_size({"width": 360, "height": 740})
    page.goto(f"{site.url}/")
    page.wait_for_load_state("networkidle")

    left, right = _margins(page, "main.page")
    assert left == 0
    assert right == 0
    assert page.evaluate("document.documentElement.scrollWidth") == 360
