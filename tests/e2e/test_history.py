"""The history page in a browser. The rows are invented: two years with a dip
below cost and a recovery, a dividend each quarter and a gap."""

import datetime as dt
import math
from contextlib import closing
from decimal import Decimal

import pytest
from playwright.sync_api import Page, expect
from tests.conftest import today
from tests.e2e.conftest import NARROW, Site, log_in

from repository import snapshots
from setup.db import connect

pytestmark = pytest.mark.e2e

ROWS = 900


def add_history(site: Site) -> None:
    last = today()
    with closing(connect(site.database)) as conn:
        for n in range(ROWS):
            if 500 <= n < 512:  # the machine was off
                continue
            day = last - dt.timedelta(days=ROWS - 1 - n)
            cost = Decimal(120000 + (n // 60) * 2500)
            # Floats only to shape the invented curve; stored to the cent.
            swing = 0.09 * math.sin(n / 45) + 0.00012 * n - 0.03
            if 560 <= n < 680:
                swing -= 0.16 * math.sin(math.pi * (n - 560) / 120)
            value = (cost * Decimal(str(1 + swing))).quantize(Decimal("0.01"))
            collected = Decimal(900 + (n // 91) * 640)
            snapshots.save(
                conn,
                day,
                cost=cost,
                value=value,
                cash=Decimal(0),
                unrealised=value - cost,
                realised=Decimal(0),
                dividends_collected=collected,
                expected_annual_dividends=Decimal(0),
            )
        conn.commit()


@pytest.fixture
def history(page: Page, site: Site) -> Site:
    add_history(site)
    log_in(page, site)
    return site


def test_the_ranges_are_links(page: Page, history: Site) -> None:
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on(
        "console",
        lambda m: errors.append(m.text) if m.type == "error" else None,
    )
    page.goto(f"{history.url}/history")
    ranges = page.get_by_role("navigation", name="Range")
    expect(ranges.locator("[aria-current=page]")).to_contain_text("1Y")
    for label, key in (("1M", "1m"), ("6M", "6m"), ("All", "all"), ("1Y", "1y")):
        ranges.get_by_role("link", name=label).click()
        page.wait_for_url(f"{history.url}/history?range={key}")
        expect(ranges.locator("[aria-current=page]")).to_contain_text(label)
        expect(page.get_by_role("img", name="Value and cost from")).to_be_visible()
    page.wait_for_load_state("networkidle")
    assert errors == []


def test_no_sideways_scroll_at_360(page: Page, history: Site) -> None:
    page.set_viewport_size(NARROW)
    for query in ("?range=1m", "?range=1y", "?range=all", "?range=all&page=2"):
        page.goto(f"{history.url}/history{query}")
        page.wait_for_load_state("networkidle")
        width = page.evaluate("document.documentElement.scrollWidth")
        assert width <= 360, query
    for link in page.get_by_role("navigation", name="Range").get_by_role("link").all():
        box = link.bounding_box()
        assert box
        assert min(box["width"], box["height"]) >= 44


def test_hide_masks_the_figures_and_the_axis(page: Page, history: Site) -> None:
    page.goto(f"{history.url}/history?range=all")
    axis = page.locator(".chart-scale .amount-value")
    expect(axis.first).to_be_visible()
    page.get_by_role("button", name="Hide amounts").click()
    shown = page.locator("main .amount-value:visible")
    expect(shown).to_have_count(0)
    assert "S$ " not in page.locator("main").inner_text().replace("(S$)", "")


def test_a_range_link_shows_where_the_keyboard_is(page: Page, history: Site) -> None:
    page.goto(f"{history.url}/history")
    link = page.get_by_role("navigation", name="Range").get_by_role("link", name="6M")
    for _ in range(20):
        page.keyboard.press("Tab")
        if link.evaluate("e => e === document.activeElement"):
            break
    expect(link).to_be_focused()
    expect(link).to_have_css("outline-style", "solid")
    page.keyboard.press("Enter")
    page.wait_for_url(f"{history.url}/history?range=6m")
