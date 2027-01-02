"""The yearly page in a browser. The figures are invented, and of eight figures:
four years, three markets and one year of losses."""

import datetime as dt
import re
from contextlib import closing
from decimal import Decimal
from typing import Literal

import pytest
from playwright.sync_api import Page, expect
from tests.e2e.conftest import NARROW, Site, log_in

from domain.ledger import Txn
from repository import instruments, transactions
from setup.db import connect

pytestmark = pytest.mark.e2e

Kind = Literal["Buy", "Sell", "Div"]


def add_years(site: Site) -> None:
    """The demo's own trades give way to these; its rates stay."""
    with closing(connect(site.database)) as conn:
        conn.execute("DELETE FROM cash_entries")
        conn.execute("DELETE FROM transactions")

        def add(market: str, name: str, rows: list[tuple[str, Kind, str, str]]) -> None:
            number = instruments.create(
                conn, name=name, market_code=market, category="Growth"
            )
            for day, kind, units, price in rows:
                txn = Txn(
                    None,
                    dt.date.fromisoformat(day),
                    kind,
                    Decimal(units),
                    Decimal(price),
                    Decimal(0),
                    None,
                )
                transactions.insert(conn, number, txn, None)

        add(
            "SGD",
            "Juniper Works",
            [
                ("2023-01-03", "Buy", "2000000", "20"),
                ("2023-06-01", "Div", "2000000", "2.5"),
                ("2024-06-01", "Div", "2000000", "3.1"),
                ("2024-09-02", "Sell", "500000", "38"),
                ("2025-06-02", "Div", "1500000", "3.4"),
                ("2025-08-01", "Sell", "500000", "6.5"),
                ("2026-06-01", "Div", "1000000", "6.17"),
                ("2026-07-01", "Sell", "400000", "31.25"),
            ],
        )
        add(
            "USD",
            "Quartz Systems",
            [
                ("2023-02-01", "Buy", "100000", "90"),
                ("2024-05-01", "Div", "100000", "4.2"),
                ("2025-02-03", "Sell", "40000", "31"),
                ("2026-03-02", "Sell", "30000", "140"),
                ("2026-05-04", "Div", "30000", "4.5"),
            ],
        )
        add(
            "GBP",
            "Alder Global Fund",
            [
                ("2023-03-01", "Buy", "50000", "100"),
                ("2023-12-01", "Div", "50000", "1.9"),
                ("2025-12-01", "Div", "50000", "2.1"),
            ],
        )
        conn.commit()


@pytest.fixture
def yearly(page: Page, site: Site) -> Site:
    add_years(site)
    log_in(page, site)
    return site


def test_no_sideways_scroll_at_360(page: Page, yearly: Site) -> None:
    page.set_viewport_size(NARROW)
    page.goto(f"{yearly.url}/yearly")
    page.wait_for_load_state("networkidle")
    assert page.evaluate("document.documentElement.scrollWidth") <= 360
    # Eight figures in S$, and no amount runs past its cell or its sheet.
    expect(page.locator(".year-base").first).to_be_visible()
    assert re.search(r"\d\d,\d{3},\d{3}", page.locator("main").inner_text())
    rights = page.locator("main .amount:visible").evaluate_all(
        "found => found.map(e => e.getBoundingClientRect().right)"
    )
    assert max(rights) <= 360
    expect(page.locator(".year-native:visible")).to_have_count(0)


def add_nine_figures(site: Site) -> None:
    """A year of a gain and one of a loss, each figure in the hundred millions."""
    with closing(connect(site.database)) as conn:
        conn.execute("DELETE FROM cash_entries")
        conn.execute("DELETE FROM transactions")
        for market, name in (("SGD", "Juniper Works"), ("USD", "Quartz Systems")):
            number = instruments.create(
                conn, name=name, market_code=market, category="Growth"
            )
            rows: list[tuple[str, Kind, str, str]] = [
                ("2024-01-03", "Buy", "20000000", "20"),
                ("2025-06-02", "Div", "20000000", "12.3456789"),
                ("2025-08-01", "Sell", "10000000", "32.3456789"),
                ("2026-06-01", "Div", "20000000", "11.1"),
                ("2026-08-03", "Sell", "10000000", "0.5"),
            ]
            for day, kind, units, price in rows:
                txn = Txn(
                    None,
                    dt.date.fromisoformat(day),
                    kind,
                    Decimal(units),
                    Decimal(price),
                    Decimal(0),
                    None,
                )
                transactions.insert(conn, number, txn, None)
        conn.commit()


def test_nine_figures_stay_on_the_sheet_at_320(page: Page, site: Site) -> None:
    add_nine_figures(site)
    log_in(page, site)
    page.set_viewport_size({"width": 320, "height": 700})
    page.goto(f"{site.url}/yearly")
    page.wait_for_load_state("networkidle")
    assert re.search(r"\d{3},\d{3},\d{3}\.\d\d", page.locator("main").inner_text())
    assert page.evaluate("document.documentElement.scrollWidth") <= 320
    # Nothing runs past the inside of its sheet.
    past = page.locator("main .sheet").evaluate(
        """sheet => {
            const edge = sheet.getBoundingClientRect().right - sheet.clientLeft;
            return [...sheet.querySelectorAll('table, td, .amount, .row-figure')]
                .filter(e => e.getClientRects().length)
                .filter(e => e.getBoundingClientRect().right > edge + 0.5)
                .map(e => e.textContent.trim());
        }"""
    )
    assert past == []
    # A mark stays beside its figure: their middles are on one line.
    apart = page.locator("main .figure-change:has([aria-hidden])").evaluate_all(
        """found => found.filter(e => {
            const middle = box => (box.top + box.bottom) / 2;
            const mark = e.querySelector('[aria-hidden]').getClientRects()[0];
            const figure = e.querySelector('.amount').getClientRects()[0];
            return Math.abs(middle(mark) - middle(figure)) > 6;
        }).map(e => e.textContent.trim())"""
    )
    assert apart == []


def test_a_wrapped_native_amount_ends_where_the_base_one_does(
    page: Page, site: Site
) -> None:
    add_nine_figures(site)
    log_in(page, site)
    page.set_viewport_size({"width": 576, "height": 800})
    page.goto(f"{site.url}/yearly")
    page.wait_for_load_state("networkidle")
    # The right edges of the writing itself, where the two are on two lines.
    gaps = page.locator("main .year-table td:has(.year-native)").evaluate_all(
        """cells => cells.map(cell => {
            const ink = name => cell.querySelector(name + ' .amount')
                .getBoundingClientRect();
            const native = ink('.year-native'), base = ink('.year-base');
            return native.bottom <= base.top + 2 ? base.right - native.right : null;
        }).filter(gap => gap !== null)"""
    )
    assert gaps, "no amount wrapped"
    assert max(abs(gap) for gap in gaps) < 1


def test_a_wide_screen_has_the_native_amounts_and_one_scale(
    page: Page, yearly: Site
) -> None:
    page.set_viewport_size({"width": 1440, "height": 900})
    page.goto(f"{yearly.url}/yearly")
    expect(page.locator(".year-native:visible").first).to_contain_text("US$")
    widths = page.locator(".year-bar").evaluate_all(
        "bars => bars.map(b => b.getBoundingClientRect().width)"
    )
    assert max(widths) - min(widths) < 1
    # The tables' columns line up from one year to the next.
    columns = page.locator(".year-table thead th:nth-child(2)").evaluate_all(
        "heads => heads.map(h => h.getBoundingClientRect().right)"
    )
    assert len(columns) == 4
    assert max(columns) - min(columns) < 1
    # The year of losses says so and is hatched, not told by colour alone.
    losses = page.get_by_role("region", name="2025")
    expect(losses).to_contain_text("Realised loss")
    expect(losses.locator("rect.bar-loss")).to_have_attribute("fill", "url(#hatch)")


def test_no_console_errors_and_the_dark_theme(page: Page, yearly: Site) -> None:
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on(
        "console",
        lambda m: errors.append(m.text) if m.type == "error" else None,
    )
    page.emulate_media(color_scheme="dark")
    page.goto(f"{yearly.url}/yearly")
    page.wait_for_load_state("networkidle")
    expect(page.locator("html")).to_have_attribute("data-bs-theme", "dark")
    expect(page.locator(".year-bar .bar-ink").first).to_have_css(
        "fill", "rgb(233, 239, 233)"
    )
    assert errors == []


def test_hide_masks_every_figure(page: Page, yearly: Site) -> None:
    page.goto(f"{yearly.url}/yearly")
    main = page.locator("main")
    amount = re.compile(r"(S\$|US\$)\s*−?\d{1,3}(,\d{3})")
    assert amount.search(main.aria_snapshot())
    page.get_by_role("button", name="Hide amounts").click()
    expect(page.locator("main .amount-value:visible")).to_have_count(0)
    assert not amount.search(main.inner_text())
    assert not amount.search(main.aria_snapshot())


def test_a_year_link_shows_where_the_keyboard_is(page: Page, yearly: Site) -> None:
    page.goto(f"{yearly.url}/yearly")
    link = page.get_by_role("link", name="Transactions in 2025")
    for _ in range(20):
        page.keyboard.press("Tab")
        if link.evaluate("e => e === document.activeElement"):
            break
    expect(link).to_be_focused()
    expect(link).to_have_css("outline-style", "solid")
    page.keyboard.press("Enter")
    page.wait_for_url(f"{yearly.url}/transactions?year=2025")


def test_it_is_reached_from_more(page: Page, yearly: Site) -> None:
    page.locator(".bottom-nav").get_by_role("button", name="More").click()
    page.locator(".bottom-nav").get_by_role("link", name="Yearly").click()
    page.wait_for_url(f"{yearly.url}/yearly")
    expect(page.get_by_role("heading", level=1)).to_have_text("Yearly")
