"""Sizes, labels and colours, measured in a real browser."""

from contextlib import closing
from decimal import Decimal

import pytest
from playwright.sync_api import Page, expect
from tests.conftest import today
from tests.e2e.conftest import DESKTOP, NARROW, PHONE, Site, log_in, pages

from domain.ledger import Txn
from repository import instruments, transactions
from setup.db import connect

pytestmark = pytest.mark.e2e


def width_of(page: Page) -> int:
    width: int = page.evaluate("document.documentElement.scrollWidth")
    return width


def test_no_horizontal_scroll_at_360(page: Page, site: Site) -> None:
    page.set_viewport_size({"width": 360, "height": 740})
    page.goto(f"{site.url}/login")
    assert width_of(page) <= 360
    log_in(page, site)
    for path in pages(site):
        page.goto(site.url + path)
        page.wait_for_load_state("networkidle")
        assert width_of(page) <= 360, path


def add_unbroken_text(site: Site) -> tuple[int, int]:
    """Text with nowhere to break, longer than the forms allow (an import may)."""
    with closing(connect(site.database)) as conn:
        instrument_id = instruments.create(
            conn, name="N" * 200, market_code="SGD", category="Growth"
        )
        instruments.update_details(
            conn,
            instrument_id,
            category="Growth",
            sector="S" * 200,
            ticker="T" * 200,
            manual_price=Decimal(2),
            annual_dividend_per_unit=None,
            today=today(),
        )
        buy = Txn(None, today(), "Buy", Decimal(1), Decimal(1), Decimal(1), None)
        txn_id = transactions.insert(conn, instrument_id, buy, "R" * 200)
        conn.commit()
    return instrument_id, txn_id


def test_long_text_does_not_widen_any_page(page: Page, site: Site) -> None:
    log_in(page, site)
    instrument_id, txn_id = add_unbroken_text(site)
    paths = [
        "/",
        "/holdings/SGD",
        f"/instruments/{instrument_id}",
        "/transactions",
        f"/transactions?instrument={instrument_id}",
        "/transactions/new",
        f"/transactions/new?instrument={instrument_id}",
        f"/transactions/{txn_id}/edit",
    ]
    for size in (NARROW, DESKTOP):
        page.set_viewport_size(size)
        for path in paths:
            page.goto(site.url + path)
            page.wait_for_load_state("networkidle")
            for summary in page.locator("summary:visible").all():
                summary.click()
            assert width_of(page) <= size["width"], path

    page.set_viewport_size({"width": 360, "height": 740})
    page.goto(f"{site.url}/transactions/new")
    page.get_by_role("combobox", name="Instrument").fill("NNN")
    expect(page.get_by_role("option").first).to_contain_text("NNN")
    assert width_of(page) <= 360
    # The message after saving repeats the name.
    page.get_by_role("option").first.click()
    page.locator("#units").fill("1")
    page.locator("#price").fill("1")
    page.get_by_role("button", name="Save").click()
    expect(page.get_by_role("status")).to_contain_text("Buy saved.")
    # The list then repeats the name.
    expect(page.locator("#txn-list > li").first).to_contain_text("NNN")
    assert width_of(page) <= 360


_SMALL_TARGETS = """
() => {
  const small = [];
  document.querySelectorAll(
    "a[href], button, input:not([type=hidden]), select, textarea, summary, label.btn, "
    + "label.check-line"
  ).forEach((el) => {
    // The skip link is off screen until focused; a btn-check is its label, and
    // the whole of a check-line is its box's target.
    if (el.matches(".skip-link, .btn-check, .check-line input")) return;
    if (!el.checkVisibility({ checkVisibilityCSS: true })) return;
    const box = el.getBoundingClientRect();
    if (box.width < 43.9 || box.height < 43.9) {
      small.push(`${Math.round(box.width)}x${Math.round(box.height)} ` +
                 el.outerHTML.slice(0, 120));
    }
  });
  return small;
}
"""


def test_touch_targets_at_least_44px(page: Page, site: Site) -> None:
    page.goto(f"{site.url}/login")
    assert page.evaluate(_SMALL_TARGETS) == []
    log_in(page, site)
    for size in (PHONE, DESKTOP):
        page.set_viewport_size(size)
        for path in pages(site):
            page.goto(site.url + path)
            page.wait_for_load_state("networkidle")
            for summary in page.locator("summary:visible").all():
                summary.click()
            assert page.evaluate(_SMALL_TARGETS) == [], path
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto(f"{site.url}/")
    page.locator(".bottom-nav").get_by_role("button", name="More").click()
    assert page.evaluate(_SMALL_TARGETS) == []


_UNLABELLED = """
() => Array.from(
    document.querySelectorAll("input:not([type=hidden]), select, textarea"))
  .filter((el) => el.checkVisibility({ checkVisibilityCSS: true }))
  .filter((el) => !(el.labels && el.labels.length) &&
                  !el.getAttribute("aria-label") &&
                  !el.getAttribute("aria-labelledby"))
  .map((el) => el.outerHTML)
"""


def test_every_input_has_a_label(page: Page, site: Site) -> None:
    page.goto(f"{site.url}/login")
    assert page.evaluate(_UNLABELLED) == []
    log_in(page, site)
    for path in pages(site):
        page.goto(site.url + path)
        page.wait_for_load_state("networkidle")
        for summary in page.locator("summary:visible").all():
            summary.click()
        assert page.evaluate(_UNLABELLED) == [], path


# --- colour contrast (WCAG 2.2 AA) ------------------------------------------

# For every piece of visible text: its colour, and the backgrounds behind it
# from the nearest outwards, each as [r, g, b, alpha] from the computed style.
_TEXT_COLOURS = """
() => {
  const canvas = document.createElement("canvas");
  canvas.width = canvas.height = 1;
  const context = canvas.getContext("2d", { willReadFrequently: true });
  const rgba = (colour) => {
    const parts = colour.match(/^rgba?\\(([^)]*)\\)$/);
    if (parts) {
      const n = parts[1].split(/[ ,\\/]+/).map(Number);
      return [n[0], n[1], n[2], n.length > 3 ? n[3] : 1];
    }
    context.clearRect(0, 0, 1, 1);
    context.fillStyle = colour;
    context.fillRect(0, 0, 1, 1);
    const d = context.getImageData(0, 0, 1, 1).data;
    return [d[0], d[1], d[2], d[3] / 255];
  };
  const found = [];
  const add = (el, style, text) => {
    const layers = [];
    for (let node = el; node; node = node.parentElement) {
      const layer = rgba(getComputedStyle(node).backgroundColor);
      if (layer[3] > 0) layers.push(layer);
    }
    found.push({
      text: text.slice(0, 40),
      where: el.tagName + "." + el.className,
      colour: rgba(style.color),
      layers,
      large: parseFloat(style.fontSize) >= 24 ||
             (parseFloat(style.fontSize) >= 18.66 && style.fontWeight >= 700),
    });
  };
  document.querySelectorAll("body *").forEach((el) => {
    if (el.closest("script, style, option, .visually-hidden, .skip-link")) return;
    if (!el.checkVisibility({ checkVisibilityCSS: true })) return;
    const own = Array.from(el.childNodes)
      .filter((node) => node.nodeType === 3)
      .map((node) => node.textContent.trim())
      .join("");
    if (own) add(el, getComputedStyle(el), own);
    if (el.matches("input:not([type=radio]), select") && el.value) {
      add(el, getComputedStyle(el), el.value);
    }
    if (el.matches("input[placeholder]") && !el.value) {
      add(el, getComputedStyle(el, "::placeholder"), el.placeholder);
    }
  });
  return found;
}
"""

Colour = tuple[float, float, float]


def over(top: list[float], below: Colour) -> Colour:
    alpha = top[3]
    red, green, blue = (top[i] * alpha + below[i] * (1 - alpha) for i in range(3))
    return red, green, blue


def luminance(colour: Colour) -> float:
    def linear(channel: float) -> float:
        c = channel / 255
        return float(c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4)

    red, green, blue = (linear(c) for c in colour)
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def ratio(one: Colour, other: Colour) -> float:
    low, high = sorted((luminance(one), luminance(other)))
    return (high + 0.05) / (low + 0.05)


def test_contrast_formula() -> None:
    assert ratio((0, 0, 0), (255, 255, 255)) == pytest.approx(21)
    assert ratio((119, 119, 119), (255, 255, 255)) == pytest.approx(4.48, abs=0.01)


def low_contrast(page: Page) -> list[str]:
    # Colours move over 150ms on a theme change or focus: measure them at rest.
    page.wait_for_timeout(250)
    failures = []
    for item in page.evaluate(_TEXT_COLOURS):
        background: Colour = (255, 255, 255)
        for layer in reversed(item["layers"]):
            background = over(layer, background)
        measured = ratio(over(item["colour"], background), background)
        if measured < (3 if item["large"] else 4.5):
            failures.append(f"{measured:.2f} {item['where']} {item['text']!r}")
    return sorted(set(failures))


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_text_contrast_meets_aa(page: Page, site: Site, theme: str) -> None:
    page.emulate_media(color_scheme="dark" if theme == "dark" else "light")
    failures: dict[str, list[str]] = {}

    def check(name: str) -> None:
        page.wait_for_load_state("networkidle")
        if found := low_contrast(page):
            failures[name] = found

    page.goto(f"{site.url}/login")
    check("login")
    page.get_by_label("Username").fill("someone")
    page.get_by_label("Password").fill("wrong")
    page.get_by_role("button", name="Log in").click()
    check("login refused")
    log_in(page, site)
    for size in (PHONE, DESKTOP):
        page.set_viewport_size(size)
        for path in pages(site):
            page.goto(site.url + path)
            for summary in page.locator("summary:visible").all():
                summary.click()
            check(f"{path} {size['width']}")

    page.set_viewport_size({"width": 390, "height": 844})
    page.goto(f"{site.url}/transactions/new")
    page.get_by_role("button", name="Save").click()
    check("refused form")
    orchid = site.instrument_id("SGD", "Orchid Bank")
    for units, kind in (("1", "Sell"), ("999999", "Sell")):
        page.goto(f"{site.url}/transactions/new?instrument={orchid}")
        page.get_by_text(kind, exact=True).click()
        page.locator("#units").fill(units)
        page.locator("#price").fill("1")  # a loss
        expect(page.locator("#preview")).to_be_visible()
        page.wait_for_timeout(500)
        check(f"preview of selling {units}")
    page.locator("#units").fill("1")
    page.get_by_role("button", name="Save").click()
    check("saved")
    page.get_by_role("button", name="Hide amounts").click()
    check("amounts hidden")
    assert failures == {}


# Each ink on each surface it is written on, as the browser resolves the tokens,
# and the writing on a filled button.
_INKS = """
() => {
  const colour = (name) => {
    const probe = document.createElement("span");
    probe.style.color = `var(${name})`;
    document.body.append(probe);
    const found = getComputedStyle(probe).color.match(/[0-9.]+/g).map(Number);
    probe.remove();
    return found.slice(0, 3);
  };
  const pairs = {};
  for (const ink of ["--ink", "--ink-soft", "--green-ink", "--red-ink", "--ochre"]) {
    for (const surface of ["--paper", "--sheet"]) {
      pairs[`${ink} on ${surface}`] = [colour(ink), colour(surface)];
    }
  }
  const button = getComputedStyle(document.querySelector(".btn-primary"));
  pairs["filled button"] = [button.color, button.backgroundColor]
    .map((value) => value.match(/[0-9.]+/g).map(Number).slice(0, 3));
  return pairs;
}
"""


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_every_ink_meets_aa_on_paper_and_sheet(
    page: Page, site: Site, theme: str
) -> None:
    page.emulate_media(color_scheme="dark" if theme == "dark" else "light")
    log_in(page, site)
    expect(page.locator("html")).to_have_attribute("data-bs-theme", theme)
    pairs = page.evaluate(_INKS)
    assert len(pairs) == 11
    found = {name: ratio(tuple(a), tuple(b)) for name, (a, b) in pairs.items()}
    assert {name: r for name, r in found.items() if r < 4.5} == {}
    # Green is the gain's alone: the filled buttons are ink.
    green, red = pairs["--green-ink on --sheet"][0], pairs["--red-ink on --sheet"][0]
    assert max(green) == green[1]
    assert max(red) == red[0]
    assert pairs["filled button"][1] == pairs["--ink on --sheet"][0]


# --- the preview on a phone -------------------------------------------------


def test_preview_stays_in_view_while_typing_on_a_phone(page: Page, site: Site) -> None:
    log_in(page, site)
    orchid = site.instrument_id("SGD", "Orchid Bank")
    page.goto(f"{site.url}/transactions/new?instrument={orchid}")
    page.locator("#units").fill("7")
    page.locator("#price").fill("40")
    expect(page.locator('[data-p="total"]')).to_have_text("S$ 280.00")

    nav = page.locator(".bottom-nav").bounding_box()
    preview = page.locator("#preview").bounding_box()
    save = page.get_by_role("button", name="Save").bounding_box()
    assert nav
    assert preview
    assert save
    assert preview["y"] >= 0
    assert preview["y"] + preview["height"] <= save["y"]
    assert save["y"] + save["height"] <= nav["y"]
    assert preview["height"] <= 260, "compact"

    # Moving through the fields never leaves one underneath the panel.
    for name in ("date", "units", "price", "fees", "remarks"):
        field = page.locator(f"#{name}")
        page.get_by_role("combobox", name="Instrument").focus()
        page.keyboard.press("Escape")
        page.evaluate("window.scrollTo(0, 0)")
        field.focus()
        box = field.bounding_box()
        panel = page.locator("#preview").bounding_box()
        assert box
        assert panel
        assert box["y"] + box["height"] <= panel["y"], name


def test_preview_sits_beside_the_form_on_a_desktop(page: Page, site: Site) -> None:
    log_in(page, site)
    page.set_viewport_size({"width": 1280, "height": 800})
    page.goto(f"{site.url}/transactions/new")
    units = page.locator("#units").bounding_box()
    preview = page.locator("#preview").bounding_box()
    assert units
    assert preview
    assert preview["x"] > units["x"] + units["width"]
