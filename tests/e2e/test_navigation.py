"""Getting about, and what the bars say, in a real browser."""

import pytest
from playwright.sync_api import Page, ViewportSize, expect
from tests.e2e.conftest import NARROW, PHONE, Site, log_in, pages

pytestmark = pytest.mark.e2e

# What stays on screen over the page: anything fixed that can be seen there.
_FIXED = """() => [...document.querySelectorAll("body *")]
  .filter((el) => getComputedStyle(el).position === "fixed")
  .filter((el) => el.checkVisibility({ checkVisibilityCSS: true }))
  .filter((el) => {
    const box = el.getBoundingClientRect();
    return box.bottom > 0 && box.top < innerHeight && box.width > 0;
  })
  .map((el) => el.className)"""


@pytest.mark.parametrize("size", [PHONE, NARROW], ids=["phone", "narrow"])
def test_the_bottom_bar_has_five_items_and_nothing_else_floats(
    page: Page, site: Site, size: ViewportSize
) -> None:
    page.set_viewport_size(size)
    log_in(page, site)
    for path in pages(site):
        page.goto(site.url + path)
        page.wait_for_load_state("networkidle")
        items = page.locator(".bottom-nav .nav-link:visible")
        expect(items).to_have_text(
            ["Summary", "Holdings", "Add", "Transactions", "More"]
        )
        assert page.evaluate(_FIXED) == ["bottom-nav d-md-none"], path
        # Five in one row, none pushed off the side.
        boxes = [box for item in items.all() if (box := item.bounding_box())]
        assert len(boxes) == 5
        assert all(
            a["x"] + a["width"] <= b["x"]
            for a, b in zip(boxes, boxes[1:], strict=False)
        )
        assert boxes[-1]["x"] + boxes[-1]["width"] <= size["width"], path


# The ink bar is a pseudo-element, so its box comes from its computed style.
_MARKER = """(item) => {
  const box = item.getBoundingClientRect();
  const bar = getComputedStyle(item, "::before");
  const left = box.left + parseFloat(bar.left);
  const label = document.createRange();
  label.selectNodeContents(item.firstElementChild);
  const text = label.getBoundingClientRect();
  return { left, right: left + parseFloat(bar.width),
           item: [box.left, box.right], label: [text.left, text.right] };
}"""


@pytest.mark.parametrize("size", [PHONE, NARROW], ids=["phone", "narrow"])
def test_the_current_page_marker_spans_its_item(
    page: Page, site: Site, size: ViewportSize
) -> None:
    page.set_viewport_size(size)
    log_in(page, site)
    marked = set()
    for path in pages(site):
        page.goto(site.url + path)
        page.evaluate("document.fonts.ready")
        current = page.locator(".bottom-nav .nav-item:has(> .active)")
        if not current.count():
            continue
        found = current.evaluate(_MARKER)
        marked.add(current.inner_text())
        left, right = found["item"]
        assert abs(found["left"] - left) <= 1, path
        assert abs(found["right"] - right) <= 1, path
        # Nor is the label wider than the bar that stands over it.
        assert found["label"][0] >= left, path
        assert found["label"][1] <= right, path
    # "More" is marked on the cash pages, which are inside it.
    assert marked == {"Summary", "Holdings", "Add", "Transactions", "More"}


def test_add_in_the_bottom_bar_leads_to_the_form(page: Page, site: Site) -> None:
    log_in(page, site)
    page.locator(".bottom-nav").get_by_role("link", name="Add transaction").click()
    expect(page).to_have_url(f"{site.url}/transactions/new")
    expect(page.get_by_role("heading", level=1)).to_be_visible()
    expect(page.get_by_role("button", name="Save buy")).to_be_visible()


def test_the_save_button_names_what_it_saves(page: Page, site: Site) -> None:
    log_in(page, site)
    page.goto(f"{site.url}/transactions/new")
    for kind, label in (
        ("Sell", "Save sale"),
        ("Div", "Save dividend"),
        ("Split", "Save split"),
        ("Buy", "Save buy"),
    ):
        page.get_by_text(kind, exact=True).click()
        expect(page.get_by_role("button", name=label)).to_be_visible()


def test_the_bars_are_drawn_and_said_in_words(page: Page, site: Site) -> None:
    log_in(page, site)
    bars = page.locator("main .bar-drawing:visible")
    expect(bars).to_have_count(3)  # the demo's three markets
    for bar in bars.all():
        # What was paid, and what was gained or lost beyond it.
        assert bar.locator("rect").count() == 2
        box = bar.bounding_box()
        assert box
        assert box["width"] > 100
    for equivalent in page.locator("main .market-bar .visually-hidden").all():
        expect(equivalent).to_contain_text("cost")
        expect(equivalent).to_contain_text("worth")


def test_without_motion_the_bars_do_not_grow(page: Page, site: Site) -> None:
    log_in(page, site)
    grow = page.locator(".bar-grow").first
    name = "e => getComputedStyle(e).animationName"
    assert grow.evaluate(name) == "none"
    page.emulate_media(reduced_motion="no-preference")
    assert grow.evaluate(name) == "bar-grow"


def test_the_width_axis_of_the_font_is_in_use(page: Page, site: Site) -> None:
    """A condensed setting of the same words really is narrower."""
    log_in(page, site)
    page.evaluate("document.fonts.ready")
    widths = page.evaluate(
        """() => ["62%", "100%", "125%"].map((stretch) => {
             const probe = document.createElement("span");
             probe.textContent = "Orchid Bank 1,234,567.89";
             probe.style.cssText = "position:absolute;white-space:nowrap;" +
               "font:400 40px Archivo;font-stretch:" + stretch;
             document.body.append(probe);
             const width = probe.getBoundingClientRect().width;
             probe.remove();
             return width;
           })"""
    )
    assert page.evaluate("document.fonts.check('40px Archivo')")
    assert widths[0] < widths[1] * 0.85 < widths[1] < widths[2] / 1.1, widths
