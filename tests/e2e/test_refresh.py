"""Refreshing prices by touch, on demo data and its stand-in feed."""

from contextlib import closing

import pytest
from playwright.sync_api import ConsoleMessage, Page, expect
from tests.conftest import today
from tests.e2e.conftest import NARROW, Site, log_in
from tests.e2e.test_layout import low_contrast, width_of

from setup.db import connect

pytestmark = pytest.mark.e2e


def mark(site: Site) -> None:
    """One holding whose fetch failed, and one whose ticker was never checked."""
    with closing(connect(site.database)) as conn:
        conn.execute(
            "UPDATE instruments SET last_fetch_failed_on = ? WHERE name = ?",
            (today().isoformat(), "Lantern Utilities"),
        )
        conn.execute(
            "UPDATE instruments SET ticker_checked = 0 WHERE name = ?",
            ("Orchid Bank",),
        )
        conn.commit()


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_a_tap_refreshes_the_prices(page: Page, site: Site, theme: str) -> None:
    errors: list[str] = []

    def note(message: ConsoleMessage) -> None:
        if message.type in ("error", "warning"):
            errors.append(message.text)

    page.on("console", note)
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.emulate_media(color_scheme="dark" if theme == "dark" else "light")
    page.set_viewport_size(NARROW)
    mark(site)
    log_in(page, site)

    page.goto(f"{site.url}/holdings/SGD")
    for tag in ("stale since", "ticker not checked"):
        expect(page.locator(".tag:visible", has_text=tag)).to_have_count(1)
    assert low_contrast(page) == []
    assert width_of(page) <= NARROW["width"]

    button = page.get_by_role("button", name="Refresh prices")
    box = button.bounding_box()
    assert box
    assert box["height"] >= 44
    button.click()
    expect(page.get_by_role("status")).to_have_text("14 prices updated.")
    expect(page).to_have_url(f"{site.url}/holdings/SGD")
    expect(page.locator(".tag:visible", has_text="stale since")).to_have_count(0)
    expect(page.get_by_text("Prices last refreshed")).to_be_visible()
    assert width_of(page) <= NARROW["width"]
    assert low_contrast(page) == []

    page.goto(site.url + "/")
    page.get_by_role("button", name="Refresh prices").click()
    expect(page.get_by_role("status")).to_contain_text("less than a minute ago")
    assert width_of(page) <= NARROW["width"]
    assert errors == []
