"""The export page in a real browser."""

import re
from pathlib import Path

import pytest
from playwright.sync_api import Browser, Locator, Page, Route, expect
from tests.conftest import PASSWORD, USERNAME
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
            page.get_by_role("button", name=name).click()
        assert re.fullmatch(
            rf"portfolio-export-\d{{4}}-\d\d-\d\d\.{ending}",
            download.value.suggested_filename,
        )
        assert Path(download.value.path()).read_bytes().startswith(b"PK")
    assert page.url == f"{site.url}/export"
    assert errors == []


WORKBOOK = 'form[action="/export/portfolio.xlsx"] button'
CSV_FILES = 'form[action="/export/portfolio.zip"] button'


def press(page: Page, button: Locator) -> None:
    """A real click that, unlike ``Locator.click``, does not wait for the
    page that the click asks for."""
    button.scroll_into_view_if_needed()
    box = button.bounding_box()
    assert box
    page.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)


def unanswered(page: Page) -> list[str]:
    """Downloads that bring nothing and leave the page where it is, which is all
    the page sees while a real one is being made. Returns what was asked for."""
    asked: list[str] = []

    def nothing(route: Route) -> None:
        asked.append(route.request.url)
        route.fulfill(status=204)

    page.route("**/export/portfolio.*", nothing)
    return asked


def test_a_second_click_asks_for_nothing_and_the_button_comes_back(
    page: Page, site: Site
) -> None:
    log_in(page, site)
    # The page's timers move only when told to.
    page.clock.install()
    page.goto(f"{site.url}/export")
    asked = unanswered(page)
    workbook, csv_files = page.locator(WORKBOOK), page.locator(CSV_FILES)
    press(page, workbook)
    expect(workbook).to_be_disabled()
    expect(workbook).to_have_text("Preparing…")
    # The other download would drop this one just as well.
    expect(csv_files).to_be_disabled()
    expect(csv_files).to_have_text("Download as CSV files (.zip)")
    press(page, workbook)
    press(page, csv_files)
    page.clock.run_for(9_000)
    expect(workbook).to_be_disabled()
    assert len(asked) == 1
    page.clock.run_for(2_000)
    expect(workbook).to_be_enabled()
    expect(workbook).to_have_text("Download as one workbook (.xlsx)")
    expect(csv_files).to_be_enabled()
    with page.expect_request("**/export/portfolio.zip"):
        press(page, csv_files)
    expect(csv_files).to_be_disabled()


def test_the_buttons_come_back_with_a_page_kept_by_the_browser(
    page: Page, site: Site
) -> None:
    log_in(page, site)
    page.goto(f"{site.url}/export")
    unanswered(page)
    csv_files = page.locator(CSV_FILES)
    press(page, csv_files)
    expect(csv_files).to_be_disabled()
    page.evaluate(
        "window.dispatchEvent(new PageTransitionEvent('pageshow', {persisted: true}))"
    )
    expect(csv_files).to_be_enabled()
    expect(csv_files).to_have_text("Download as CSV files (.zip)")
    expect(page.locator(WORKBOOK)).to_be_enabled()


def test_it_downloads_with_scripts_off(browser: Browser, site: Site) -> None:
    context = browser.new_context(java_script_enabled=False)
    try:
        page = context.new_page()
        log_in(page, site)
        page.goto(f"{site.url}/export")
        with page.expect_download() as download:
            page.locator(WORKBOOK).click()
        assert download.value.suggested_filename.endswith(".xlsx")
    finally:
        context.close()


def test_a_session_that_ran_out_ends_on_the_page(page: Page, site: Site) -> None:
    log_in(page, site)
    page.goto(f"{site.url}/export")
    page.context.clear_cookies()
    page.get_by_role("button", name="Download as one workbook (.xlsx)").click()
    page.wait_for_url(f"{site.url}/login?next=/export")
    page.get_by_label("Username").fill(USERNAME)
    page.get_by_label("Password").fill(PASSWORD)
    page.get_by_role("button", name="Log in").click()
    page.wait_for_url(f"{site.url}/export")
    expect(page.get_by_role("heading", name="Export", level=1)).to_be_visible()
