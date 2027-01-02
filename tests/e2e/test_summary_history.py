"""The summary's small history chart in a browser. The rows are invented."""

import re

import pytest
from playwright.sync_api import Page, expect
from tests.e2e.conftest import NARROW, Site, log_in
from tests.e2e.test_history import add_history

pytestmark = pytest.mark.e2e

# The dates move with today, so any will do; that there are two is what counts.
_DATE = r"\d{1,2} \w{3} \d{4}"
NAME = re.compile(
    r"^Value \(solid\) and cost \(dashed\) over the last 12 months\. "
    rf"Shown from {_DATE} to {_DATE}\. Open history\.$"
)


@pytest.fixture
def summary(page: Page, site: Site) -> Site:
    add_history(site)
    log_in(page, site)
    return site


def test_the_chart_is_one_link_to_history(page: Page, summary: Site) -> None:
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on(
        "console",
        lambda m: errors.append(m.text) if m.type == "error" else None,
    )
    page.goto(summary.url + "/")
    link = page.get_by_role("link", name=NAME)
    expect(link).to_be_visible()
    expect(link.locator("polyline.chart-value")).to_have_count(1)
    for _ in range(40):
        page.keyboard.press("Tab")
        if link.evaluate("e => e === document.activeElement"):
            break
    expect(link).to_be_focused()
    expect(link).to_have_css("outline-style", "solid")
    page.keyboard.press("Enter")
    page.wait_for_url(f"{summary.url}/history")
    page.wait_for_load_state("networkidle")
    assert errors == []


def test_it_is_small_and_fits_a_360_phone(page: Page, summary: Site) -> None:
    page.set_viewport_size(NARROW)
    page.goto(summary.url + "/")
    assert page.evaluate("document.documentElement.scrollWidth") <= 360
    plot = page.locator(".summary-chart .chart-plot").bounding_box()
    assert plot
    assert 60 <= plot["height"] <= 120
    assert plot["width"] > 250
    dates = page.locator(".summary-chart .chart-dates span")
    expect(dates).to_have_count(2)
    first, last = dates.first.bounding_box(), dates.last.bounding_box()
    assert first
    assert last
    assert abs(first["x"] - plot["x"]) < 2
    assert abs(last["x"] + last["width"] - plot["x"] - plot["width"]) < 2


def test_hiding_amounts_leaves_no_figure_on_it(page: Page, summary: Site) -> None:
    page.goto(summary.url + "/")
    page.get_by_role("button", name="Hide amounts").click()
    link = page.locator(".summary-chart")
    assert "S$" not in link.inner_text()
    assert "S$" not in link.aria_snapshot()
    expect(link.locator("polyline.chart-value")).to_be_visible()


def test_without_history_there_is_no_chart(page: Page, site: Site) -> None:
    site.holdings_only()
    log_in(page, site)
    expect(page.locator(".summary-chart")).to_have_count(0)
