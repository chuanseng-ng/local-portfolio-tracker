"""A live server with demo data, and a browser to drive it.

Set ``PLAYWRIGHT_CHROMIUM_PATH`` to use a particular Chromium. Without it,
Playwright's own is used; on a machine where that build is missing but
``/opt/pw-browsers/chromium`` exists, that one is used instead.
"""

import os
import threading
from collections.abc import Iterator
from contextlib import closing
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Page, Playwright, ViewportSize
from tests.conftest import PASSWORD, USERNAME
from werkzeug.serving import make_server

from main import create_app
from repository import instruments
from setup.config import Config
from setup.db import DB_FILENAME, connect

PHONE: ViewportSize = {"width": 390, "height": 844}
NARROW: ViewportSize = {"width": 360, "height": 740}
DESKTOP: ViewportSize = {"width": 1280, "height": 800}
_MACHINE_CHROMIUM = Path("/opt/pw-browsers/chromium")


@pytest.fixture(scope="session")
def browser_type_launch_args(
    browser_type_launch_args: dict[str, Any], playwright: Playwright
) -> dict[str, Any]:
    args = dict(browser_type_launch_args)
    path = os.environ.get("PLAYWRIGHT_CHROMIUM_PATH")
    bundled = Path(playwright.chromium.executable_path)
    if not path and not bundled.exists() and _MACHINE_CHROMIUM.exists():
        path = str(_MACHINE_CHROMIUM)
    if path:
        args["executable_path"] = path
    return args


@pytest.fixture
def browser_context_args(browser_context_args: dict[str, Any]) -> dict[str, Any]:
    # Without motion, a page is where it is going to be as soon as it is asked
    # (Bootstrap otherwise scrolls smoothly).
    return browser_context_args | {
        "viewport": PHONE,
        "color_scheme": "light",
        "reduced_motion": "reduce",
    }


@dataclass
class Site:
    url: str
    database: Path

    def holdings_only(self) -> None:
        """Take away the demo's cash, other holdings, balances and history, for
        a test that starts them from nothing."""
        with closing(connect(self.database)) as conn:
            conn.executescript(
                "DELETE FROM cash_entries; DELETE FROM manual_holdings;"
                "DELETE FROM retirement_balances; DELETE FROM snapshots;"
            )

    def transaction_count(self) -> int:
        """All of them: the list page shows only its first fifty."""
        with closing(connect(self.database)) as conn:
            found = conn.execute("SELECT COUNT(*) FROM transactions").fetchone()
        return int(found[0])

    def instrument_id(self, market_code: str, name: str) -> int:
        with closing(connect(self.database)) as conn:
            found = instruments.find_by_name(conn, market_code, name)
        assert found, name
        return found.id


@pytest.fixture
def site(config: Config) -> Iterator[Site]:
    """The app on a free port, filled with the demo portfolio."""
    app = create_app(replace(config, demo=True))
    server = make_server("127.0.0.1", 0, app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield Site(f"http://127.0.0.1:{server.server_port}", config.data_dir / DB_FILENAME)
    server.shutdown()
    thread.join()
    server.server_close()


def log_in(page: Page, site: Site) -> None:
    page.goto(f"{site.url}/login")
    page.get_by_label("Username").fill(USERNAME)
    page.get_by_label("Password").fill(PASSWORD)
    page.get_by_role("button", name="Log in").click()
    page.wait_for_url(f"{site.url}/")


def pages(site: Site) -> list[str]:
    """One path for every kind of logged-in page."""
    orchid = site.instrument_id("SGD", "Orchid Bank")
    manual = site.instrument_id("GBP", "Meridian Private Income Fund")
    return [
        "/",
        "/holdings/SGD",
        "/holdings/USD?closed=1",
        "/holdings/GBP?sort=gain",
        "/holdings/TWD",  # empty state
        f"/instruments/{orchid}",
        f"/instruments/{manual}",
        "/instruments/new?market=SGD",
        "/transactions",
        "/transactions?type=Split",
        "/transactions?year=1999",  # nothing matches
        "/transactions/new",
        f"/transactions/new?instrument={orchid}",
        "/transactions/1/edit",
        "/cash",
        "/cash/new",
        "/other-assets",
        "/other-assets/funds/new",
        "/other-assets/balances/new",
        "/history",
        "/yearly",
        "/markets",
        "/markets/new",
        "/markets/TWD/edit",
        "/markets/TWD/remove",
        "/export",
        "/export/restore",
    ]
