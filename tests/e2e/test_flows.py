"""What a user does, in a real browser."""

import pytest
from playwright.sync_api import (
    ConsoleMessage,
    Page,
    Response,
    ViewportSize,
    expect,
)
from tests.e2e.conftest import DESKTOP, PHONE, Site, log_in, pages

pytestmark = pytest.mark.e2e


def fill_buy(page: Page, site: Site, units: str = "7", price: str = "40") -> None:
    orchid = site.instrument_id("SGD", "Orchid Bank")
    page.goto(f"{site.url}/transactions/new?instrument={orchid}")
    page.locator("#units").fill(units)
    page.locator("#price").fill(price)


def test_login_add_buy_and_undo(page: Page, site: Site) -> None:
    log_in(page, site)
    before = site.transaction_count()
    page.goto(f"{site.url}/")
    page.get_by_role("link", name="Add transaction").click()
    # The page swaps its plain list for the search box once its script has
    # run; waiting for the box keeps the test from taking hold of the list.
    expect(page.locator("#instrument-search")).to_be_visible()
    page.get_by_role("combobox", name="Instrument").fill("Orchid")
    page.get_by_role("option", name="Orchid Bank").click()
    page.get_by_role("textbox", name="Units", exact=True).fill("7")
    page.get_by_role("textbox", name="Price (S$)").fill("40")
    page.get_by_role("button", name="Save").click()
    expect(page.get_by_role("status")).to_contain_text("Buy saved.")
    newest = page.locator("#txn-list > li").first
    expect(newest).to_contain_text("Buy 7 Orchid Bank")
    expect(newest).to_contain_text("at S$ 40.00")

    page.get_by_role("button", name="Undo").click()
    expect(page.get_by_role("status")).to_contain_text("Undone")
    assert site.transaction_count() == before


def test_preview_appears_before_save(page: Page, site: Site) -> None:
    log_in(page, site)
    before = site.transaction_count()
    fill_buy(page, site)
    preview = page.locator("#preview")
    expect(preview.locator('[data-p="total"]')).to_have_text("S$ 280.00")
    expect(preview.locator('[data-p="after_units"]')).not_to_have_text("–")
    assert site.transaction_count() == before


def test_hide_amounts_masks_money_and_persists(page: Page, site: Site) -> None:
    log_in(page, site)
    figure = page.locator(".statement .amount-value").first
    expect(figure).to_be_visible()
    # The percentage and the bars are not money, and stay.
    percent = page.locator(".statement strong").last
    bar = page.locator(".market-bar .bar-ink").first
    said = percent.inner_text()
    page.get_by_role("button", name="Hide amounts").click()
    expect(figure).to_be_hidden()
    page.reload()
    expect(figure).to_be_hidden()
    mask = "e => getComputedStyle(e, '::after').content"
    assert page.locator(".statement .amount").first.evaluate(mask) == '"•••"'
    assert "%" in said
    expect(percent).to_have_text(said)
    expect(bar).to_be_visible()

    manual = site.instrument_id("GBP", "Meridian Private Income Fund")
    page.goto(f"{site.url}/instruments/{manual}")
    page.get_by_text("Edit details").click()
    field = page.get_by_label("Manual price (US$)")
    security = "e => getComputedStyle(e).webkitTextSecurity"
    assert field.evaluate(security) == "disc"
    field.focus()
    assert field.evaluate(security) == "none"

    page.get_by_role("button", name="Hide amounts").click()
    page.get_by_label("Ticker").focus()
    assert field.evaluate(security) == "none"


def test_theme_toggle_persists(page: Page, site: Site) -> None:
    log_in(page, site)
    root = page.locator("html")
    expect(root).to_have_attribute("data-bs-theme", "light")
    page.get_by_role("button", name="Dark theme").click()
    expect(root).to_have_attribute("data-bs-theme", "dark")
    page.reload()
    expect(root).to_have_attribute("data-bs-theme", "dark")


# --- no errors anywhere -----------------------------------------------------

_RECORD_CSP = """
window.cspViolations = [];
document.addEventListener("securitypolicyviolation", (event) => {
  window.cspViolations.push(event.violatedDirective + " " + event.blockedURI);
});
"""


class Problems:
    """Everything that went wrong in a page since it was opened."""

    def __init__(self, page: Page) -> None:
        self.page = page
        self.found: list[str] = []
        page.add_init_script(_RECORD_CSP)
        page.on("console", self._console)
        page.on("pageerror", lambda error: self.found.append(f"script: {error}"))
        page.on("response", self._response)

    def _console(self, message: ConsoleMessage) -> None:
        if message.type in ("error", "warning"):
            self.found.append(f"{self.page.url}: {message.text}")

    def _response(self, response: Response) -> None:
        if response.status >= 400:
            self.found.append(f"{response.status} {response.url}")

    def check(self) -> None:
        self.page.wait_for_load_state("networkidle")
        self.found += self.page.evaluate("window.cspViolations")
        assert self.found == [], self.page.url


def test_no_console_errors_or_csp_violations(page: Page, site: Site) -> None:
    problems = Problems(page)
    page.goto(f"{site.url}/login")
    problems.check()
    log_in(page, site)
    for size in (PHONE, DESKTOP):
        page.set_viewport_size(size)
        for path in pages(site):
            page.goto(site.url + path)
            problems.check()

    # The scripted parts: theme, masking, menus, type-ahead, preview, undo.
    page.set_viewport_size(PHONE)
    page.goto(f"{site.url}/")
    page.get_by_role("button", name="Dark theme").click()
    page.get_by_role("button", name="Hide amounts").click()
    page.locator(".bottom-nav").get_by_role("button", name="More").click()
    problems.check()
    page.goto(f"{site.url}/holdings/SGD")
    page.get_by_role("button", name="Sort: Name").click()
    problems.check()
    page.goto(f"{site.url}/transactions/new")
    page.get_by_role("combobox", name="Instrument").fill("Orchid")
    page.get_by_role("option", name="Orchid Bank").click()
    page.locator("#units").fill("7")
    page.locator("#price").fill("40")
    expect(page.locator('[data-p="total"]')).to_have_text("S$ 280.00")
    page.get_by_role("button", name="Save").click()
    expect(page.get_by_role("button", name="Undo")).to_be_visible()
    problems.check()


def test_the_page_for_a_stale_form_has_no_errors(page: Page, site: Site) -> None:
    log_in(page, site)
    problems = Problems(page)
    page.goto(f"{site.url}/transactions/new")
    page.eval_on_selector("#txn-form [name=csrf_token]", "e => { e.value = 'x' }")
    page.get_by_role("button", name="Save").click()
    page.wait_for_load_state("networkidle")
    # The refusal itself is the one expected complaint.
    problems.found = [text for text in problems.found if "400" not in text]
    problems.check()


def test_the_browser_finds_the_favicon(page: Page, site: Site) -> None:
    page.goto(f"{site.url}/login")
    links = page.eval_on_selector_all(
        "link[rel*=icon], link[rel=manifest]", "all => all.map(e => e.href)"
    )
    assert len(links) >= 4
    for url in [*links, f"{site.url}/favicon.ico"]:
        assert page.request.get(url).status == 200, url


# --- keyboard ---------------------------------------------------------------

# Marks what a keyboard user must be able to get to: every visible control,
# and one stop for each group of radio buttons.
_MARK_CONTROLS = """
() => {
  const radios = new Set();
  const names = [];
  document.querySelectorAll(
    "a[href], button, input:not([type=hidden]), select, textarea, summary"
  ).forEach((el, index) => {
    if (el.disabled || !el.checkVisibility({ checkVisibilityCSS: true })) return;
    if (el.type === "radio") {
      if (radios.has(el.name) || !el.checked) return;
      radios.add(el.name);
    }
    el.dataset.stop = String(index);
    names.push(String(index));
  });
  return names;
}
"""

# The focused control, and whether a focus ring shows on it (for a button-like
# radio, on its label).
_FOCUSED = """
() => {
  const el = document.activeElement;
  const shown = el.classList.contains("btn-check") ? el.nextElementSibling : el;
  const style = getComputedStyle(shown);
  const box = shown.getBoundingClientRect();
  // What is on top at its middle: not a bar or panel that stays on screen.
  const hit = document.elementFromPoint(box.x + box.width / 2, box.y + box.height / 2);
  return {
    stop: el.dataset.stop || null,
    what: el.outerHTML.slice(0, 120),
    ring: style.outlineStyle !== "none" && parseFloat(style.outlineWidth) >= 2,
    uncovered: Boolean(hit && (shown.contains(hit) || hit.contains(shown))),
  };
}
"""


@pytest.mark.parametrize("size", [PHONE, DESKTOP], ids=["phone", "desktop"])
def test_every_control_is_reachable_by_tab_with_a_focus_ring(
    page: Page, site: Site, size: ViewportSize
) -> None:
    log_in(page, site)
    page.set_viewport_size(size)
    for path in pages(site):
        page.goto(site.url + path)
        page.wait_for_load_state("networkidle")
        expected = set(page.evaluate(_MARK_CONTROLS))
        reached: set[str] = set()
        # A date field takes several presses, hence the room to spare.
        for _ in range(len(expected) * 2 + 20):
            page.keyboard.press("Tab")
            focused = page.evaluate(_FOCUSED)
            if focused["stop"] is None:
                continue
            assert focused["ring"], f"{path}: no ring on {focused['what']}"
            assert focused["uncovered"], f"{path}: hidden {focused['what']}"
            reached.add(focused["stop"])
            if reached == expected:
                break
        missed = [
            page.eval_on_selector(f'[data-stop="{stop}"]', "e => e.outerHTML")[:120]
            for stop in expected - reached
        ]
        assert not missed, path


def test_skip_link_goes_to_the_content(page: Page, site: Site) -> None:
    log_in(page, site)
    link = page.get_by_role("link", name="Skip to content")
    expect(link).not_to_be_in_viewport()
    page.keyboard.press("Tab")
    expect(link).to_be_focused()
    expect(link).to_be_in_viewport()
    page.keyboard.press("Enter")
    expect(page.locator("main")).to_be_focused()
    page.keyboard.press("Tab")
    assert page.evaluate("!!document.activeElement.closest('main')")


def test_menus_work_from_the_keyboard(page: Page, site: Site) -> None:
    log_in(page, site)
    page.locator(".bottom-nav").get_by_role("button", name="More").press("Enter")
    page.keyboard.press("ArrowDown")
    expect(page.get_by_role("link", name="Cash", exact=True)).to_be_focused()
    page.keyboard.press("ArrowDown")
    expect(page.get_by_role("link", name="History", exact=True)).to_be_focused()
    page.keyboard.press("ArrowDown")
    expect(page.get_by_role("link", name="Yearly", exact=True)).to_be_focused()
    page.keyboard.press("ArrowDown")
    expect(page.get_by_role("link", name="Other assets")).to_be_focused()
    page.keyboard.press("ArrowDown")
    expect(page.get_by_role("link", name="Markets", exact=True)).to_be_focused()
    page.keyboard.press("ArrowDown")
    expect(page.get_by_role("link", name="Import from spreadsheet")).to_be_focused()
    page.keyboard.press("ArrowDown")
    expect(page.get_by_role("link", name="Export", exact=True)).to_be_focused()
    page.keyboard.press("ArrowDown")
    expect(page.get_by_role("button", name="Log out")).to_be_focused()


def test_type_ahead_works_with_arrows_and_enter(page: Page, site: Site) -> None:
    log_in(page, site)
    page.goto(f"{site.url}/transactions/new")
    box = page.get_by_role("combobox", name="Instrument")
    box.focus()
    page.keyboard.type("co")
    options = page.get_by_role("option")
    expect(options.first).to_contain_text("Cobalt Cloud")
    page.keyboard.press("ArrowDown")
    expect(options.first).to_have_attribute("aria-selected", "true")
    page.keyboard.press("ArrowDown")
    second = options.nth(1).locator("span").inner_text()
    page.keyboard.press("ArrowUp")
    page.keyboard.press("ArrowDown")
    page.keyboard.press("Enter")
    expect(page.get_by_role("listbox")).to_be_hidden()
    chosen = "e => e.selectedOptions[0].dataset.name"
    assert page.eval_on_selector("#instrument_id", chosen) == second
    expect(box).to_have_value(second)
