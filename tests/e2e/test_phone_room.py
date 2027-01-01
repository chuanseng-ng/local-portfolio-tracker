"""Room on a phone: errors clear the bottom bar, and the controls take two rows."""

from typing import Any

import pytest
from playwright.sync_api import Page, ViewportSize, expect
from tests.e2e.conftest import NARROW, Site, log_in
from tests.e2e.test_layout import width_of

pytestmark = pytest.mark.e2e

SHORT: ViewportSize = {"width": 360, "height": 800}


def box_of(page: Page, selector: str) -> dict[str, Any]:
    box = page.locator(selector).bounding_box()
    assert box, selector
    return dict(box)


def clear_of_the_bar(page: Page) -> None:
    error = box_of(page, ".invalid-feedback:visible")
    bar = box_of(page, ".bottom-nav")
    assert error["y"] + error["height"] <= bar["y"], (error, bar)
    assert error["y"] >= 0, error


@pytest.mark.parametrize("height", [640, 740, 800])
@pytest.mark.parametrize("where", ["new", "edit"])
def test_an_unknown_tickers_error_clears_the_bottom_bar(
    page: Page, site: Site, where: str, height: int
) -> None:
    page.set_viewport_size({"width": 360, "height": height})
    log_in(page, site)
    if where == "new":
        page.goto(f"{site.url}/instruments/new?market=SGD")
        page.get_by_label("Name").fill("Heron Foods")
        save = "Save instrument"
    else:
        orchid = site.instrument_id("SGD", "Orchid Bank")
        page.goto(f"{site.url}/instruments/{orchid}")
        page.get_by_text("Edit details").click()
        save = "Save details"
    page.get_by_label("Ticker").fill("XYZ")
    page.get_by_role("button", name=save).click()
    expect(page.get_by_label("Ticker")).to_be_focused()
    clear_of_the_bar(page)


def test_the_controls_take_two_rows_and_a_line(page: Page, site: Site) -> None:
    page.set_viewport_size(SHORT)
    log_in(page, site)
    page.goto(f"{site.url}/holdings/SGD")
    add = box_of(page, ".tools a:has-text('Add instrument')")
    refresh = box_of(page, ".tools button:has-text('Refresh prices')")
    line = box_of(page, ".tools .refresh p")
    sort = box_of(page, ".tools button:has-text('Sort')")
    closed = box_of(page, ".tools a:has-text('Show closed')")
    assert round(add["y"]) == round(refresh["y"])
    assert add["x"] + add["width"] <= refresh["x"]
    assert line["y"] >= refresh["y"] + refresh["height"]
    assert round(sort["y"]) == round(closed["y"])
    assert sort["y"] >= line["y"] + line["height"]
    assert width_of(page) <= NARROW["width"]
