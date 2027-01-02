"""Exporting one app and restoring into a fresh one, in a real browser."""

import os
import threading
from collections.abc import Iterator
from contextlib import closing
from dataclasses import replace
from pathlib import Path

import pytest
from playwright.sync_api import FilePayload, Page, expect
from tests.e2e.conftest import DESKTOP, NARROW, Site, log_in
from tests.e2e.test_layout import width_of
from tests.restore import files
from werkzeug.serving import make_server

from demo.seed import seed
from feed.fake import FakeFeed
from main import create_app
from setup.config import Config
from setup.db import DB_FILENAME, connect, migrate

pytestmark = pytest.mark.e2e

TICK = "Delete everything in the app and restore this export"


def serve(config: Config) -> Iterator[Site]:
    server = make_server(
        "127.0.0.1", 0, create_app(config, feed=FakeFeed({})), threaded=True
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield Site(f"http://127.0.0.1:{server.server_port}", config.data_dir / DB_FILENAME)
    server.shutdown()
    thread.join()
    server.server_close()


@pytest.fixture
def seeded(config: Config) -> Iterator[Site]:
    """The invented portfolio, in an app that is not in demo mode."""
    config = replace(config, data_dir=config.data_dir / "seeded")
    config.data_dir.mkdir()
    with closing(connect(config.data_dir / DB_FILENAME)) as conn:
        migrate(conn)
        seed(conn)
    yield from serve(config)


@pytest.fixture
def fresh(config: Config) -> Iterator[Site]:
    """A new app, with nothing recorded."""
    yield from serve(replace(config, data_dir=config.data_dir / "fresh"))


def zip_file(data: bytes) -> FilePayload:
    return {"name": "export.zip", "mimeType": "application/zip", "buffer": data}


def watch(page: Page) -> list[str]:
    said: list[str] = []
    page.on(
        "console",
        lambda m: said.append(m.text) if m.type in ("error", "warning") else None,
    )
    page.on("pageerror", lambda error: said.append(str(error)))
    return said


def shot(page: Page, name: str) -> None:
    """Saved only when a folder is named for them."""
    if folder := os.environ.get("PORTFOLIO_SHOTS"):
        page.screenshot(path=Path(folder) / f"{name}.png", full_page=True)


def download(page: Page, site: Site) -> bytes:
    page.goto(f"{site.url}/export")
    with page.expect_download() as found:
        page.get_by_role("button", name="Download as CSV files (.zip)").click()
    return Path(found.value.path()).read_bytes()


def check(page: Page, site: Site, data: bytes) -> None:
    page.goto(f"{site.url}/export")
    page.get_by_role("link", name="Restore from an export").click()
    page.get_by_label("Export file (.zip, up to 10 MB)").set_input_files(zip_file(data))
    page.get_by_role("button", name="Check this file").click()


def test_a_seeded_app_restored_into_a_fresh_one(
    page: Page, seeded: Site, fresh: Site
) -> None:
    page.set_viewport_size(NARROW)
    said = watch(page)
    log_in(page, seeded)
    figure = page.locator(".statement").first.inner_text()
    assert "You hold S$" in figure
    data = download(page, seeded)

    page.context.clear_cookies()
    log_in(page, fresh)
    expect(page.locator(".statement").first).not_to_contain_text("You hold S$")
    page.goto(f"{fresh.url}/export/restore")
    assert width_of(page) <= NARROW["width"]
    shot(page, "form-phone")
    page.set_viewport_size(DESKTOP)
    shot(page, "form-desktop")
    page.set_viewport_size(NARROW)
    check(page, fresh, data)
    expect(page.get_by_role("heading", name="What would be restored")).to_be_visible()
    assert width_of(page) <= NARROW["width"]
    shot(page, "check-phone")
    page.set_viewport_size(DESKTOP)
    shot(page, "check-desktop")
    page.set_viewport_size(NARROW)

    page.get_by_label("Choose the same file again").set_input_files(zip_file(data))
    page.get_by_label(TICK).check()
    page.get_by_role("button", name="Restore ").click()
    page.wait_for_url(f"{fresh.url}/")
    expect(page.get_by_role("status").first).to_contain_text(
        "Export restored. Every row was compared with the file and matches."
    )
    expect(page.get_by_role("status").nth(1)).to_contain_text(
        "saved as backups/before-restore-"
    )
    assert page.locator(".statement").first.inner_text() == figure
    assert width_of(page) <= NARROW["width"]
    shot(page, "result-phone")
    page.set_viewport_size(DESKTOP)
    shot(page, "result-desktop")
    assert said == []


def test_a_refused_file_leaves_the_app_as_it_was(page: Page, seeded: Site) -> None:
    page.set_viewport_size(NARROW)
    log_in(page, seeded)
    figure = page.locator(".statement").first.inner_text()
    data = download(page, seeded)

    def oversold(found: files.Document) -> None:
        table = found["tables"]["transactions"]
        at = table["columns"].index("type")
        table["rows"][0][at] = "Sell"

    check(page, seeded, files.changed(data, oversold))
    expect(page.get_by_role("alert")).to_contain_text(
        "The export is damaged or was changed: transactions, row 1"
    )
    expect(page.get_by_role("alert")).to_contain_text("Nothing was changed.")
    expect(page.get_by_role("button", name="Check this file")).to_be_visible()
    assert width_of(page) <= NARROW["width"]
    shot(page, "refused-phone")
    page.goto(f"{seeded.url}/")
    assert page.locator(".statement").first.inner_text() == figure
    assert not (seeded.database.parent / "backups").exists()


def test_a_file_too_large_gets_the_sentence_page(page: Page, fresh: Site) -> None:
    log_in(page, fresh)
    check(page, fresh, b"x" * (11 * 1024 * 1024))
    expect(page.get_by_role("alert")).to_have_text("The file is larger than 10 MB.")
