"""On a phone, the "+" button sits over no figure when a page first opens."""

from typing import Any

import pytest
from playwright.sync_api import Page, ViewportSize
from tests.e2e.conftest import Site, log_in

pytestmark = pytest.mark.e2e

PHONES: list[ViewportSize] = [
    {"width": 390, "height": 844},
    {"width": 360, "height": 800},
]

# What the button covers: the figures on screen that it touches, and the figures
# of a list row whose column it reaches into, so that no scrolled position that
# a different portfolio might open at could put one under it.
MEASURE = """() => {
  const box = (node) => node.getBoundingClientRect();
  const button = box(document.getElementById("add-transaction"));
  const nav = box(document.querySelector(".bottom-nav"));
  const shown = [...document.querySelectorAll(".amount")]
    .filter((node) => box(node).width > 0);
  const across = (r) => r.left < button.right && r.right > button.left;
  const down = (r) => r.top < button.bottom && r.bottom > button.top;
  return {
    size: [button.width, button.height],
    gap: nav.top - button.bottom,
    right: window.innerWidth - button.right,
    figures: shown.length,
    covered: shown.filter((n) => across(box(n)) && down(box(n)))
      .map((n) => n.textContent.trim()),
    inColumn: shown.filter((n) => n.closest(".row-link, .stat-list"))
      .filter((n) => across(box(n))).map((n) => n.textContent.trim()),
  };
}"""


@pytest.mark.parametrize("size", PHONES, ids=["390x844", "360x800"])
def test_the_add_button_covers_no_figure(
    page: Page, site: Site, size: ViewportSize
) -> None:
    page.set_viewport_size(size)
    log_in(page, site)
    for path in (
        "/",
        "/holdings/SGD",
        "/holdings/USD",
        "/holdings/GBP",
        "/transactions",
    ):
        page.goto(site.url + path)
        page.wait_for_load_state("networkidle")
        page.evaluate("document.fonts.ready")
        found: dict[str, Any] = page.evaluate(MEASURE)
        assert found["figures"], path
        assert found["covered"] == [], path
        assert found["inColumn"] == [], path
        # Small, and just above the bottom bar at the right edge.
        assert found["size"] == [48, 48], path
        assert 0 <= found["gap"] <= 12, path
        assert 0 <= found["right"] <= 8, path
