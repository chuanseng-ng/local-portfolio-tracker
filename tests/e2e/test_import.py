"""Importing a built workbook in a real browser, on a phone."""

import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import FilePayload, Page, expect
from tests.e2e.conftest import NARROW, Site, log_in
from tests.e2e.test_layout import width_of
from tests.importer import workbook
from werkzeug.serving import make_server

from main import create_app
from setup.config import Config
from setup.db import DB_FILENAME

pytestmark = pytest.mark.e2e

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
TICK = "Delete everything in the app and import again"


@pytest.fixture
def empty_site(config: Config) -> Iterator[Site]:
    """The app on a free port, with nothing recorded."""
    server = make_server("127.0.0.1", 0, create_app(config), threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield Site(f"http://127.0.0.1:{server.server_port}", config.data_dir / DB_FILENAME)
    server.shutdown()
    thread.join()
    server.server_close()


def file(data: bytes, name: str = "portfolio.xlsx") -> FilePayload:
    return {"name": name, "mimeType": XLSX, "buffer": data}


def awkward() -> bytes:
    """A workbook with long names, differences and a long formula."""
    long = "N" * 190
    sheets = workbook.happy()
    sheets["Stock Summary"].insert(
        1, ["Growth", long, None, None, None, 0, "9" * 12, 0, 0]
    )
    sheets["Transactions"][3][8] = 1006  # a running cost
    sheets["Ref"][0][1] = '="' + "x" * 400 + '"'
    return workbook.build(sheets)


def watch(page: Page) -> list[str]:
    said: list[str] = []
    page.on(
        "console",
        lambda message: (
            said.append(message.text) if message.type in ("error", "warning") else None
        ),
    )
    page.on("pageerror", lambda error: said.append(str(error)))
    return said


def narrow_and_quiet(page: Page, said: list[str]) -> None:
    page.wait_for_load_state("networkidle")
    assert width_of(page) <= NARROW["width"], page.url
    assert said == []


def small_targets(page: Page) -> list[Any]:
    """Controls in the page's body that are less than 44 px either way."""
    found = []
    selector = "main :is(a, button, input:not([type=hidden]):not([type=checkbox]))"
    for element in page.locator(f"{selector}:visible, main label.check-line").all():
        box = element.bounding_box()
        assert box
        if box["height"] < 44 or box["width"] < 44:
            found.append((element.inner_text(), box))
    return found


def choose(page: Page, data: bytes, name: str = "portfolio.xlsx") -> None:
    page.locator("input[type=file]").set_input_files(file(data, name))


def test_a_workbook_is_checked_imported_and_reported(
    page: Page, empty_site: Site
) -> None:
    page.set_viewport_size(NARROW)
    said = watch(page)
    log_in(page, empty_site)
    page.get_by_role("link", name="Coming from the spreadsheet? Import it.").click()
    narrow_and_quiet(page, said)

    data = awkward()
    choose(page, data, "F" * 150 + ".xlsx")
    assert small_targets(page) == []
    page.get_by_role("button", name="Check this file").click()
    button = page.get_by_role(
        "button", name="Import 10 transactions and 2 history rows"
    )
    expect(button).to_be_visible()
    narrow_and_quiet(page, said)
    assert small_targets(page) == []

    page.get_by_label("Choose the same file again").set_input_files(file(data))
    button.click()
    expect(page.get_by_role("status")).to_contain_text("Spreadsheet imported.")
    expect(page.locator(".statement")).to_contain_text("differ from the spreadsheet.")
    narrow_and_quiet(page, said)
    assert small_targets(page) == []

    # The formulas scroll in their own box, which the keyboard can reach.
    box = page.get_by_role("region", name="Formulas from your spreadsheet")
    assert box.evaluate("e => e.scrollWidth > e.clientWidth")
    assert box.evaluate("e => e.tabIndex") == 0

    page.get_by_role("button", name="Hide amounts").click()
    expect(box).to_be_hidden()
    expect(page.locator(".difference .amount-value").first).to_be_hidden()


def test_crypto_can_be_brought_in(page: Page, empty_site: Site) -> None:
    page.set_viewport_size(NARROW)
    said = watch(page)
    log_in(page, empty_site)
    page.goto(f"{empty_site.url}/import")
    sheets = workbook.happy()
    sheets["Stock Summary"].insert(
        1, ["Growth", "Bitby Coin", None, None, None, 0, 0, 0, 0, "Crypto"]
    )
    data = workbook.build(sheets)

    box = page.get_by_role("checkbox", name="Leave out crypto holdings")
    expect(box).to_be_checked()
    page.get_by_text("Leave out crypto holdings").click()
    expect(box).not_to_be_checked()
    choose(page, data)
    assert small_targets(page) == []
    page.get_by_role("button", name="Check this file").click()
    expect(page.get_by_text("Crypto holdings are included.")).to_be_visible()
    narrow_and_quiet(page, said)

    page.get_by_label("Choose the same file again").set_input_files(file(data))
    page.get_by_role("button", name="Import 10 transactions").click()
    expect(page.get_by_text("Crypto holdings were included.")).to_be_visible()
    narrow_and_quiet(page, said)


def test_problems_and_a_wipe(page: Page, site: Site) -> None:
    page.set_viewport_size(NARROW)
    said = watch(page)
    log_in(page, site)
    page.locator(".bottom-nav").get_by_role("button", name="More").click()
    page.get_by_role("link", name="Import from spreadsheet").click()
    narrow_and_quiet(page, said)
    assert small_targets(page) == []

    # Checking needs no tick: it changes nothing.
    sheets = workbook.happy()
    sheets["Transactions"][1][1] = "G" * 300
    choose(page, workbook.build(sheets))
    page.get_by_role("button", name="Check this file").click()
    expect(page.get_by_role("alert")).to_contain_text("Nothing was imported.")
    narrow_and_quiet(page, said)
    assert small_targets(page) == []
    # The way to try again is above what can be a long list.
    again = page.locator("input[type=file]").bounding_box()
    listed = page.get_by_text("Row 2:").bounding_box()
    assert again
    assert listed
    assert again["y"] < listed["y"]

    data = workbook.build()
    choose(page, data)
    page.get_by_role("button", name="Check this file").click()
    # The browser keeps the confirm form back until the box is ticked.
    page.get_by_label("Choose the same file again").set_input_files(file(data))
    page.get_by_role("button", name="Import 10 transactions").click()
    expect(page.get_by_label(TICK)).to_be_focused()
    page.get_by_label(TICK).check()
    page.get_by_role("button", name="Import 10 transactions").click()
    expect(page.locator(".statement")).to_contain_text("Everything matches")
    expect(page.get_by_role("status").last).to_contain_text("backups/before-import-")
    narrow_and_quiet(page, said)


def test_the_import_works_without_javascript(
    browser: Any, empty_site: Site, tmp_path: Path
) -> None:
    context = browser.new_context(java_script_enabled=False, viewport=NARROW)
    page = context.new_page()
    log_in(page, empty_site)
    page.goto(f"{empty_site.url}/import")
    data = workbook.build()
    choose(page, data)
    page.get_by_role("button", name="Check this file").click()
    page.get_by_label("Choose the same file again").set_input_files(file(data))
    page.get_by_role("button", name="Import 10 transactions").click()
    expect(page.locator(".statement")).to_contain_text("Everything matches")
    context.close()


def test_a_file_too_large_gets_the_sentence_page(page: Page, empty_site: Site) -> None:
    log_in(page, empty_site)
    page.goto(f"{empty_site.url}/import")
    choose(page, b"x" * (11 * 1024 * 1024))
    page.get_by_role("button", name="Check this file").click()
    expect(page.get_by_role("alert")).to_have_text("The file is larger than 10 MB.")
