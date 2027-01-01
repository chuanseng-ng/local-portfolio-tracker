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

# Every tag in sight, with the words and the other tags that share its place.
_BOXES = """
() => Array.from(document.querySelectorAll(".tag")).filter(
    (tag) => tag.checkVisibility()).map((tag) => {
  const box = (r) => ({ x: r.x, y: r.y, right: r.right, bottom: r.bottom });
  const home = tag.closest(".row-sub, dt, th, .market-value");
  const near = [];
  const walk = document.createTreeWalker(home, NodeFilter.SHOW_TEXT);
  for (let node = walk.nextNode(); node; node = walk.nextNode()) {
    if (!node.data.trim() || node.parentElement.closest(".tag, .visually-hidden"))
      continue;
    const range = document.createRange();
    // The words alone, not the white space about them.
    range.setStart(node, node.data.length - node.data.trimStart().length);
    range.setEnd(node, node.data.trimEnd().length);
    for (const r of range.getClientRects()) near.push(box(r));
  }
  for (const other of home.querySelectorAll(".tag"))
    if (other !== tag) near.push(box(other.getBoundingClientRect()));
  return { says: home.textContent.replace(/\\s+/g, " "),
           tag: box(tag.getBoundingClientRect()), near };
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


def gaps(page: Page) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = page.evaluate(_BOXES)
    assert found
    for one in found:
        assert one["near"], one["says"]
        for other in one["near"]:
            # A hair less than 6, for the rounding of the layout.
            assert apart(one["tag"], other) >= 5.9, (one["says"], one["tag"], other)
    return found


@pytest.mark.parametrize("width", [360, 768, 1280])
def test_tags_stand_clear_of_what_is_beside_them(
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
    found = gaps(page)
    if width == 360:
        # The case that stacks: one holding's tags do not fit on one line.
        orchid = [f for f in found if "stale since" in f["says"]]
        assert len({round(f["tag"]["y"]) for f in orchid}) > 1, orchid
    # The instrument's own page: beside "Last price", with and without one.
    for name in ("Orchid Bank", "Lantern Utilities"):
        page.goto(f"{site.url}/instruments/{site.instrument_id('SGD', name)}")
        gaps(page)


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
