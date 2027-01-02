"""History with rows that counted holdings only, in a browser. The rows are
invented."""

import datetime as dt
from contextlib import closing
from decimal import Decimal

import pytest
from playwright.sync_api import Page, expect
from tests.conftest import today
from tests.e2e.conftest import DESKTOP, NARROW, Site, log_in

from repository import snapshots
from setup.db import connect

pytestmark = pytest.mark.e2e


def add_history(site: Site) -> None:
    """Forty days, of which the sixth to third from last counted holdings
    only."""
    last = today()
    with closing(connect(site.database)) as conn:
        for n in range(40):
            part = 34 <= n < 38
            day = last - dt.timedelta(days=39 - n)
            cost = Decimal(40000 if part else 120000)
            value = cost + 500 + n * 90
            snapshots.save(
                conn,
                day,
                cost=cost,
                value=value,
                cash=Decimal(0),
                unrealised=value - cost,
                realised=Decimal(0),
                dividends_collected=Decimal(0),
                expected_annual_dividends=Decimal(0),
            )
            if part:
                conn.execute(
                    "UPDATE snapshots SET scope = 'holdings' WHERE date = ?",
                    (day.isoformat(),),
                )
        conn.commit()


def test_marked_days_are_tagged_and_fit(page: Page, site: Site) -> None:
    add_history(site)
    log_in(page, site)
    for size in (NARROW, DESKTOP):
        page.set_viewport_size(size)
        page.goto(f"{site.url}/history?range=1m")
        page.wait_for_load_state("networkidle")
        expect(page.locator(".day-row .tag")).to_have_count(4)
        expect(page.locator(".scope-note")).to_contain_text("left off the chart")
        assert page.evaluate("document.documentElement.scrollWidth") <= size["width"]
        # Each mark stays inside the date's cell, clear of the value.
        overflow = page.locator(".day-row .tag").evaluate_all(
            "tags => tags.map(t => t.getBoundingClientRect().right - "
            "t.closest('th').getBoundingClientRect().right)"
        )
        assert max(overflow) <= 0, size
