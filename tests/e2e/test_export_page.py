"""The export page in a real browser."""

import re

import pytest
from playwright.sync_api import Page, expect
from tests.e2e.conftest import NARROW, Site, log_in

pytestmark = pytest.mark.e2e


def test_the_page_fits_a_narrow_phone_and_downloads(page: Page, site: Site) -> None:
    page.set_viewport_size(NARROW)
    log_in(page, site)
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on(
        "console",
        lambda m: errors.append(m.text) if m.type == "error" else None,
    )
    page.locator(".bottom-nav").get_by_role("button", name="More").click()
    page.get_by_role("link", name="Export", exact=True).click()
    expect(page.get_by_role("heading", name="Export", level=1)).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth") <= NARROW["width"]
    for name, ending in (
        ("Download as one workbook (.xlsx)", "xlsx"),
        ("Download as CSV files (.zip)", "zip"),
    ):
        with page.expect_download() as download:
            page.get_by_role("link", name=name).click()
        assert re.fullmatch(
            rf"portfolio-export-\d{{4}}-\d\d-\d\d\.{ending}",
            download.value.suggested_filename,
        )
    assert errors == []
