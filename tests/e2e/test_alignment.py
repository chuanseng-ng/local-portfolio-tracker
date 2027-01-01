"""Tags stand clear of what is beside them, and the controls line up."""

from contextlib import closing
from typing import Any

import pytest
from playwright.sync_api import Page
from tests.conftest import today
from tests.e2e.conftest import NARROW, Site, log_in
from tests.e2e.test_refresh import mark

from setup.db import connect

pytestmark = pytest.mark.e2e

# Every tag in sight, with whatever shares its line and its container.
_BOXES = """
() => Array.from(document.querySelectorAll(".row-sub")).filter(
    (row) => row.checkVisibility() && row.querySelector(".tag")).map((row) => {
  const box = (r) => ({ x: r.x, y: r.y, right: r.right, bottom: r.bottom });
  const of = (selector) => Array.from(
    row.querySelectorAll(selector), (found) => box(found.getBoundingClientRect()));
  return { tags: of(".tag"), prices: of(".amount") };
})
"""


def apart(one: dict[str, Any], other: dict[str, Any]) -> float:
    """The clear space between two boxes, along whichever axis parts them."""
    return float(
        max(
            other["x"] - one["right"],
            one["x"] - other["right"],
            other["y"] - one["bottom"],
            one["y"] - other["bottom"],
        )
    )


@pytest.mark.parametrize("width", [360, 768])
def test_tags_touch_neither_the_price_nor_each_other(
    page: Page, site: Site, width: int
) -> None:
    mark(site)
    # One holding with every tag that can sit together, so that they wrap.
    with closing(connect(site.database)) as conn:
        conn.execute(
            "UPDATE instruments SET last_fetch_failed_on = ?, ticker_currency = 'USD' "
            "WHERE name = ?",
            (today().isoformat(), "Orchid Bank"),
        )
        conn.commit()
    page.set_viewport_size({"width": width, "height": 900})
    log_in(page, site)
    page.goto(f"{site.url}/holdings/SGD")
    rows = page.evaluate(_BOXES)
    assert rows
    for row in rows:
        tags = row["tags"]
        for place, tag in enumerate(tags):
            for price in row["prices"]:
                assert apart(tag, price) >= 4, row
            for other in tags[place + 1 :]:
                assert apart(tag, other) >= 2, row


@pytest.mark.parametrize("width", [768, 1280])
def test_the_holdings_controls_share_a_line(page: Page, site: Site, width: int) -> None:
    page.set_viewport_size({"width": width, "height": NARROW["height"]})
    log_in(page, site)
    page.goto(f"{site.url}/holdings/SGD")
    controls = [
        page.get_by_role("button", name="Sort: Name"),
        page.get_by_role("link", name="Show closed"),
        page.get_by_role("link", name="Add instrument"),
        page.get_by_role("button", name="Refresh prices"),
    ]
    boxes = [control.bounding_box() for control in controls]
    assert all(boxes)
    assert len({(round(b["y"]), round(b["height"])) for b in boxes if b}) == 1, boxes
