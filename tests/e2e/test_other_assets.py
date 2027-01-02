"""Unlisted funds and CPF in a browser. All names and figures invented."""

from contextlib import closing
from datetime import date, timedelta
from decimal import Decimal

from playwright.sync_api import Page, expect
from tests.conftest import today
from tests.e2e.conftest import DESKTOP, NARROW, Site, log_in

from repository import other_assets
from repository.other_assets import RetirementBalance, UnlistedFund
from setup.db import connect


def fill(site: Site) -> None:
    """Long names and eight-figure amounts, one fund foreign, one stale."""
    day: date = today()
    with closing(connect(site.database)) as conn:
        for name, currency, age in (
            ("N" * 100, "USD", 0),
            ("Lantern Income Plan", "SGD", 200),
            ("Maple Note", "TWD", 0),
        ):
            other_assets.add_fund(
                conn,
                UnlistedFund(
                    None,
                    name,
                    currency,
                    Decimal("98765432.10"),
                    Decimal("12345678.90"),
                    "R" * 200,
                    day - timedelta(days=age),
                ),
            )
        conn.execute("DELETE FROM fx_rates WHERE pair = 'TWD-SGD'")
        for account in ("Ordinary", "A" * 100):
            other_assets.add_balance(
                conn,
                RetirementBalance(None, account, Decimal("87654321.00"), None, day),
            )
        conn.commit()


def _no_sideways_scroll(page: Page) -> None:
    page.wait_for_load_state("networkidle")
    assert page.evaluate(
        "document.documentElement.scrollWidth <= document.documentElement.clientWidth"
    )


def _watch(page: Page) -> list[str]:
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on(
        "console",
        lambda m: errors.append(m.text) if m.type == "error" else None,
    )
    return errors


def test_update_a_funds_value_on_a_phone(page: Page, site: Site) -> None:
    page.set_viewport_size(NARROW)
    log_in(page, site)
    errors = _watch(page)
    page.locator(".bottom-nav").get_by_role("button", name="More").click()
    page.locator(".bottom-nav").get_by_role("link", name="Other assets").click()
    expect(page.get_by_text("Nothing here yet.")).to_be_visible()
    _no_sideways_scroll(page)

    page.get_by_role("link", name="Add a fund").click()
    page.wait_for_url("**/funds/new")
    page.get_by_label("Name").fill("Harbour Growth Fund")
    page.get_by_label("Cost").fill("18,000")
    page.get_by_label("Current value").fill("21000")
    _no_sideways_scroll(page)
    page.get_by_role("button", name="Save fund").click()
    expect(page.get_by_text("Fund saved.")).to_be_visible()

    page.get_by_role("link", name="Update Harbour Growth Fund").click()
    page.wait_for_url("**/edit")
    page.get_by_label("Current value").fill("22,500.50")
    _no_sideways_scroll(page)
    page.get_by_role("button", name="Save fund").click()
    expect(page.get_by_text("Fund updated.")).to_be_visible()
    expect(page.locator(".asset-row .row-figure")).to_have_text("S$ 22,500.50")
    _no_sideways_scroll(page)

    page.get_by_role("link", name="Add a balance").click()
    page.wait_for_url("**/balances/new")
    name = page.get_by_label("Name of the account")
    expect(name).to_be_hidden()
    page.get_by_label("Account", exact=True).select_option("Other")
    expect(name).to_be_visible()
    name.fill("Q" * 100)
    page.get_by_label("Amount (S$)").fill("12345678.90")
    _no_sideways_scroll(page)
    page.get_by_role("button", name="Save balance").click()
    expect(page.get_by_text("Balance saved.")).to_be_visible()
    _no_sideways_scroll(page)

    page.get_by_role("link", name="Update Harbour Growth Fund").click()
    page.wait_for_url("**/edit")
    page.get_by_role("link", name="Delete this fund").click()
    page.wait_for_url("**/delete")
    _no_sideways_scroll(page)
    page.get_by_role("button", name="Delete fund").click()
    page.get_by_role("button", name="Undo").click()
    expect(page.get_by_text("Undone.")).to_be_visible()
    expect(page.locator(".asset-row .row-name").first).to_have_text(
        "Harbour Growth Fund"
    )
    assert errors == []


def test_long_names_and_large_amounts_fit(page: Page, site: Site) -> None:
    log_in(page, site)
    fill(site)
    errors = _watch(page)
    for size in (NARROW, DESKTOP):
        page.set_viewport_size(size)
        page.goto(f"{site.url}/other-assets")
        expect(page.locator(".asset-row")).to_have_count(5)
        _no_sideways_scroll(page)
        for path in ("funds/1/edit", "funds/1/delete", "balances/2/edit"):
            page.goto(f"{site.url}/other-assets/{path}")
            expect(page.locator(".sheet-form")).to_be_visible()
            _no_sideways_scroll(page)
    assert errors == []
