"""Layout faults found in review of the passbook, measured in a real browser."""

from contextlib import closing
from datetime import date
from decimal import Decimal
from typing import Literal

import pytest
from playwright.sync_api import Page, expect
from tests.e2e.conftest import Site, log_in, pages

from domain.ledger import Txn
from repository import instruments, transactions
from setup.db import connect

pytestmark = pytest.mark.e2e


def size(page: Page, width: int, height: int = 800) -> None:
    page.set_viewport_size({"width": width, "height": height})


def visit(page: Page, url: str) -> None:
    page.goto(url)
    page.wait_for_load_state("networkidle")
    page.evaluate("document.fonts.ready")


# The header's button against the sheet under it, and anything in the header
# that spills out of it or takes two lines.
_HEADER = """() => {
  const box = (selector) => document.querySelector(selector).getBoundingClientRect();
  const row = document.querySelector(".masthead-row");
  const edge = row.getBoundingClientRect().right
             - parseFloat(getComputedStyle(row).paddingRight);
  const items = [...row.querySelectorAll("a, button")]
    .filter((el) => el.checkVisibility({ checkVisibilityCSS: true }))
    .map((el) => ({ el, r: el.getBoundingClientRect() }));
  return {
    button: box("#add-transaction").right,
    sheet: box("main .sheet").right,
    spilling: items.filter((i) => i.r.right > edge + 0.5)
      .map((i) => i.el.textContent.trim()),
    wrapped: items.filter((i) => i.r.height > 46 || i.el.scrollWidth > i.r.width + 1)
      .map((i) => i.el.textContent.trim()),
    height: row.getBoundingClientRect().height,
    width: document.documentElement.scrollWidth,
  };
}"""


@pytest.mark.parametrize("width", [768, 820, 859, 860, 900, 1024, 1280])
def test_the_header_ends_where_the_sheet_does(
    page: Page, site: Site, width: int
) -> None:
    log_in(page, site)
    size(page, width)
    for path in ("/", "/holdings/SGD", "/transactions"):
        visit(page, site.url + path)
        found = page.evaluate(_HEADER)
        assert found["button"] <= found["sheet"] + 0.5, found
        assert found["button"] >= found["sheet"] - 1.5, found
        assert found["spilling"] == [], found
        assert found["wrapped"] == [], found
        assert found["height"] < 64, found
        assert found["width"] <= width, found
        link = page.locator("#add-transaction")
        expect(link).to_have_accessible_name("Add transaction")


# Each margin date: how many lines it takes, and whether it stays in its column.
_DATES = """() => [...document.querySelectorAll(".ledger-dates .margin")].map((el) => {
  const parts = [...el.querySelectorAll("span")].map((s) => s.getBoundingClientRect());
  const style = getComputedStyle(el);
  const right = el.getBoundingClientRect().right - parseFloat(style.paddingRight);
  return {
    lines: new Set(parts.map((p) => Math.round(p.top))).size,
    spill: Math.max(...parts.map((p) => p.right)) - right,
  };
})"""


def add_long_date(site: Site) -> None:
    """A two-figure day in a wide month, which the demo need not have."""
    with closing(connect(site.database)) as conn:
        orchid = instruments.find_by_name(conn, "SGD", "Orchid Bank")
        assert orchid
        for day in (date(2026, 5, 28), date(2026, 10, 12), date(2026, 10, 9)):
            buy = Txn(None, day, "Buy", Decimal(1), Decimal(1), Decimal(0), None)
            transactions.insert(conn, orchid.id, buy, None)
        conn.commit()


@pytest.mark.parametrize(
    ("width", "lines"), [(360, 2), (390, 2), (768, 1), (991, 1), (992, 1), (1280, 1)]
)
def test_every_margin_date_is_set_the_same_way(
    page: Page, site: Site, width: int, lines: int
) -> None:
    add_long_date(site)
    log_in(page, site)
    size(page, width)
    visit(page, f"{site.url}/transactions")
    found = page.evaluate(_DATES)
    assert len(found) > 10
    assert {row["lines"] for row in found} == {lines}
    assert max(row["spill"] for row in found) <= 0.5
    assert page.evaluate("document.documentElement.scrollWidth") <= width


@pytest.mark.parametrize("width", [768, 1280])
def test_back_links_start_at_the_sheets_edge(
    page: Page, site: Site, width: int
) -> None:
    log_in(page, site)
    size(page, width)
    for path in pages(site):
        visit(page, site.url + path)
        link = page.locator(".back-link")
        if not link.count():
            continue
        back = link.bounding_box()
        sheet = page.locator("main .sheet").first.bounding_box()
        assert back
        assert sheet
        assert back["x"] == pytest.approx(sheet["x"], abs=0.5), path


def lose(site: Site, price: str) -> None:
    """Every holding in SGD priced by hand."""
    with closing(connect(site.database)) as conn:
        conn.execute(
            "UPDATE instruments SET manual_price = ?, manual_price_date = '2026-12-31'"
            " WHERE name = 'Orchid Bank'",
            (price,),
        )
        conn.commit()


@pytest.mark.parametrize("width", [992, 1280])
def test_the_bars_have_room_in_the_holdings_table(
    page: Page, site: Site, width: int
) -> None:
    log_in(page, site)
    size(page, width)
    for code in ("SGD", "USD", "GBP"):
        visit(page, f"{site.url}/holdings/{code}")
        table = page.locator(".ledger-table").bounding_box()
        cell = page.locator("th.bar-cell").bounding_box()
        wrap = page.locator(".sheet").bounding_box()
        assert table
        assert cell
        assert wrap
        assert table["width"] <= wrap["width"], code
        assert page.evaluate("document.documentElement.scrollWidth") <= width
        if width == 1280:
            assert 0.24 <= cell["width"] / table["width"] <= 0.28, code


def test_a_small_loss_can_be_seen_in_the_table(page: Page, site: Site) -> None:
    with closing(connect(site.database)) as conn:
        held = instruments.create(
            conn, name="Only", market_code="TWD", category="Growth"
        )
        buy = Txn(
            None, date(2026, 1, 2), "Buy", Decimal(100), Decimal(100), Decimal(0), None
        )
        transactions.insert(conn, held, buy, None)
        conn.execute(
            "UPDATE instruments SET manual_price = '95',"
            " manual_price_date = '2026-12-31' WHERE id = ?",
            (held,),
        )
        conn.commit()
    log_in(page, site)
    size(page, 1280)
    visit(page, f"{site.url}/holdings/TWD")
    loss = page.locator(".ledger-table .bar-loss").bounding_box()
    assert loss
    assert loss["width"] >= 6


# Where each of the summary's four income lines sits.
_LINES = """() => [...document.querySelectorAll(".summary-lines > div")].map((el) => {
  const r = el.getBoundingClientRect();
  return { x: Math.round(r.x), y: Math.round(r.y), right: r.right,
           rule: parseFloat(getComputedStyle(el).borderBottomWidth) };
})"""


@pytest.mark.parametrize(
    ("width", "columns"), [(360, 1), (768, 1), (991, 1), (992, 2), (1280, 2)]
)
def test_income_lines_use_the_width_of_a_wide_sheet(
    page: Page, site: Site, width: int, columns: int
) -> None:
    log_in(page, site)
    size(page, width)
    visit(page, f"{site.url}/")
    found = page.evaluate(_LINES)
    assert len(found) == 4
    assert len({line["x"] for line in found}) == columns
    assert len({line["y"] for line in found}) == 4 // columns
    # Ruled under each but the last of a column.
    ruled = [line["rule"] > 0 for line in found]
    assert ruled == ([True, True, True, False] if columns == 1 else [True, False] * 2)
    if columns == 2:
        sheet = page.locator("main .sheet").bounding_box()
        assert sheet
        assert sheet["x"] + sheet["width"] - found[-1]["right"] < 40


_SHOWN_ERRORS = """() => [...document.querySelectorAll("main *")]
  .filter((el) => [...el.childNodes].some(
    (n) => n.nodeType === 3 && /Cannot sell|later transaction/i.test(n.textContent)))
  .filter((el) => el.checkVisibility({ checkVisibilityCSS: true }))
  .map((el) => el.id || el.dataset.p || el.className)"""


def oversell(page: Page, site: Site) -> None:
    orchid = site.instrument_id("SGD", "Orchid Bank")
    visit(page, f"{site.url}/transactions/new?instrument={orchid}")
    page.get_by_text("Sell", exact=True).click()
    page.locator("#units").fill("999999")
    page.locator("#price").fill("1")
    page.wait_for_timeout(500)
    page.wait_for_load_state("networkidle")


def test_an_oversale_is_said_once_while_typing_and_after_saving(
    page: Page, site: Site
) -> None:
    log_in(page, site)
    oversell(page, site)
    assert page.evaluate(_SHOWN_ERRORS) == ["units-live"]
    units = page.locator("#units")
    expect(units).to_have_attribute("aria-invalid", "true")
    described = units.get_attribute("aria-describedby")
    assert described
    expect(page.locator(f"#{described.split()[0]}")).to_contain_text("cannot sell")

    # The button is disabled; this is the form sent regardless, as it can be.
    with page.expect_navigation():
        page.evaluate("document.getElementById('txn-form').requestSubmit()")
    page.wait_for_load_state("networkidle")
    page.wait_for_timeout(500)
    assert page.evaluate(_SHOWN_ERRORS) == ["units-error"]
    expect(page.locator("#units")).to_be_focused()
    field = page.locator("#units").bounding_box()
    panel = page.locator("#preview").bounding_box()
    assert field
    assert panel
    assert field["y"] + field["height"] <= panel["y"], "under the pinned panel"


def test_typing_within_what_is_held_clears_the_message(page: Page, site: Site) -> None:
    log_in(page, site)
    oversell(page, site)
    page.locator("#units").fill("1")
    expect(page.locator('[data-p="units_live"]')).to_be_hidden()
    expect(page.locator("#units")).not_to_have_attribute("aria-invalid", "true")
    assert page.locator("#units").get_attribute("aria-describedby") is None


def test_an_edit_that_breaks_a_later_sale_is_said_once(page: Page, site: Site) -> None:
    with closing(connect(site.database)) as conn:
        held = instruments.create(
            conn, name="Pier", market_code="SGD", category="Growth"
        )
        trades: list[tuple[int, Literal["Buy", "Sell"]]] = [(1, "Buy"), (2, "Sell")]
        ids = [
            transactions.insert(
                conn,
                held,
                Txn(
                    None,
                    date(2026, month, 1),
                    kind,
                    Decimal(10),
                    Decimal(1),
                    Decimal(0),
                    None,
                ),
                None,
            )
            for month, kind in trades
        ]
        conn.commit()
    log_in(page, site)
    visit(page, f"{site.url}/transactions/{ids[0]}/edit")
    page.locator("#units").fill("5")
    page.wait_for_timeout(500)
    assert len(page.evaluate(_SHOWN_ERRORS)) == 1
    page.get_by_role("button", name="Save").click()
    page.wait_for_load_state("networkidle")
    page.wait_for_timeout(500)
    assert len(page.evaluate(_SHOWN_ERRORS)) == 1
    expect(page.get_by_role("alert").first).to_be_visible()
