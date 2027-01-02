"""The Markets page in a browser, wide and narrow."""

import datetime as dt
from contextlib import closing
from decimal import Decimal

import pytest
from playwright.sync_api import Page, ViewportSize, expect
from tests.e2e.conftest import DESKTOP, NARROW, Site, log_in

from domain.ledger import Txn
from repository import instruments, prices, transactions
from setup.db import connect

pytestmark = pytest.mark.e2e

_OVERFLOW = (
    "() => document.documentElement.scrollWidth - document.documentElement.clientWidth"
)
_MARGINS = """
() => {
    const box = document.querySelector("main .sheet").getBoundingClientRect();
    return [box.left, document.documentElement.clientWidth - box.right];
}
"""


def add_market(page: Page, site: Site, name: str, currency: str) -> None:
    page.goto(f"{site.url}/markets")
    page.get_by_role("link", name="Add a market").click()
    page.get_by_label("Name").fill(name)
    page.get_by_label("Currency").fill(currency)
    page.get_by_role("button", name="Save market").click()
    expect(page.get_by_text(f"{name} added.")).to_be_visible()


@pytest.mark.parametrize("size", [DESKTOP, NARROW], ids=["1280", "360"])
def test_add_order_hide_and_remove_a_market(
    page: Page, site: Site, size: ViewportSize
) -> None:
    log_in(page, site)
    page.set_viewport_size(size)
    # The longest name there can be, so that the pages are tried with it.
    add_market(page, site, "Hong Kong HK", "HKD")

    rows = page.locator(".manage-list > li")
    expect(rows).to_have_count(5)
    expect(rows.last).to_contain_text("HKD · HK$")
    for path in ("/markets", "/markets/new", "/", "/holdings/SGD", "/yearly"):
        page.goto(f"{site.url}{path}")
        page.wait_for_load_state("networkidle")
        assert page.evaluate(_OVERFLOW) <= 0, path
    page.goto(f"{site.url}/markets")
    left, right = page.evaluate(_MARGINS)
    assert abs(left - right) <= 1
    for control in page.locator(".manage-actions .btn").all():
        box = control.bounding_box()
        assert box
        assert box["height"] >= 44

    page.get_by_role("button", name="Move up Hong Kong HK").click()
    expect(rows.nth(3)).to_contain_text("Hong Kong HK")
    page.get_by_role("button", name="Hide Hong Kong HK").click()
    expect(rows.nth(3).locator(".tag")).to_have_text("hidden")
    page.get_by_role("button", name="Show Hong Kong HK").click()
    expect(rows.nth(3).locator(".tag")).to_have_count(0)

    page.get_by_role("link", name="Remove Hong Kong HK").click()
    expect(page.get_by_role("heading", name="Remove Hong Kong HK?")).to_be_visible()
    page.get_by_role("button", name="Remove market").click()
    expect(rows).to_have_count(4)


def hold_much(site: Site, market: str) -> None:
    """A holding worth nine digits in ``market``, whose rate the demo has."""
    today = dt.datetime.now(dt.UTC).date() - dt.timedelta(days=1)
    with closing(connect(site.database)) as conn:
        instrument = instruments.create(
            conn, name="Harbour Bank", market_code=market, category="Growth"
        )
        bought = Txn(
            None, today, "Buy", Decimal(1_000_000), Decimal("987.65"), Decimal(0), None
        )
        transactions.insert(conn, instrument, bought, None)
        prices.set_feed_price(conn, instrument, today, Decimal("998.76"))
        conn.commit()


# Names of 12 characters, which is as long as one can be.
@pytest.mark.parametrize("name", ["Kuala Lumpur", "WWWWWWWWWWWW", "Australia"])
@pytest.mark.parametrize("size", [DESKTOP, NARROW], ids=["1280", "360"])
def test_a_long_name_and_its_tag_stay_clear_of_the_bar(
    page: Page, site: Site, size: ViewportSize, name: str
) -> None:
    with closing(connect(site.database)) as conn:
        # Hidden yet held, so that the row has its tag as well.
        conn.execute(
            "UPDATE markets SET label = ?, hidden = 1 WHERE code = 'USD'", (name,)
        )
        conn.commit()
    log_in(page, site)
    page.set_viewport_size(size)
    page.goto(f"{site.url}/")

    assert page.evaluate(_OVERFLOW) <= 0
    for row in page.locator(".market-row").all():
        assert not row.evaluate(
            """row => {
                const bar = row.querySelector(".market-bar").getBoundingClientRect();
                const margin = row.querySelector(".margin");
                const walker = document.createTreeWalker(margin, NodeFilter.SHOW_TEXT);
                const parts = [];
                while (walker.nextNode()) {
                    const node = walker.currentNode;
                    if (node.parentElement.closest(".visually-hidden")) continue;
                    const words = document.createRange();
                    words.selectNodeContents(node);
                    parts.push(...words.getClientRects());
                }
                return parts.some(box => box.width && box.right > bar.left + 0.5
                    && box.bottom > bar.top + 0.5 && box.top < bar.bottom - 0.5);
            }"""
        )


def test_the_widest_symbol_fits_beside_large_amounts(page: Page, site: Site) -> None:
    hold_much(site, "TWD")
    with closing(connect(site.database)) as conn:
        conn.execute("UPDATE markets SET symbol = 'WWWW' WHERE code = 'TWD'")
        conn.commit()
    log_in(page, site)
    page.set_viewport_size(NARROW)

    for path in ("/holdings/TWD", "/", "/transactions", "/markets"):
        page.goto(f"{site.url}{path}")
        page.wait_for_load_state("networkidle")
        assert page.evaluate(_OVERFLOW) <= 0, path


def test_the_button_that_moved_a_market_keeps_the_focus(page: Page, site: Site) -> None:
    log_in(page, site)
    page.goto(f"{site.url}/markets")

    page.get_by_role("button", name="Move down USD").focus()
    page.keyboard.press("Enter")

    expect(page.get_by_text("Order saved.")).to_be_visible()
    expect(page.get_by_role("button", name="Move down USD")).to_be_focused()


def test_a_market_with_records_says_why_it_stays(page: Page, site: Site) -> None:
    log_in(page, site)
    page.goto(f"{site.url}/markets")

    page.get_by_role("button", name="Hide USD").click()
    expect(page.get_by_role("alert")).to_contain_text("so it cannot be hidden")
    page.get_by_role("link", name="Remove USD").click()
    expect(page.get_by_role("alert")).to_contain_text("Hide it instead.")
    expect(page.get_by_role("button", name="Remove market")).to_have_count(0)


def test_a_market_is_added_with_the_keyboard(page: Page, site: Site) -> None:
    log_in(page, site)
    page.goto(f"{site.url}/markets/new")

    page.get_by_label("Name").focus()
    page.keyboard.type("Tokyo")
    page.keyboard.press("Tab")
    page.keyboard.type("jpy")
    page.keyboard.press("Enter")

    expect(page.get_by_text("Tokyo added.")).to_be_visible()
    expect(page.locator(".manage-list > li").last).to_contain_text("JPY · ¥")
