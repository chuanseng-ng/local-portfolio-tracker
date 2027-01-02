"""Marking a holding as expired, and undoing it, on a narrow phone."""

import re
from contextlib import closing

from playwright.sync_api import Page, expect
from tests.e2e.conftest import NARROW, Site, log_in

from repository import instruments
from setup.db import connect


def _no_sideways_scroll(page: Page) -> None:
    assert page.evaluate(
        "document.documentElement.scrollWidth <= document.documentElement.clientWidth"
    )


def test_a_long_unbroken_name_does_not_scroll_sideways(page: Page, site: Site) -> None:
    page.set_viewport_size(NARROW)
    log_in(page, site)
    orchid = site.instrument_id("SGD", "Orchid Bank")
    name = "Northwind" * 7 + "Calls123"
    assert len(name) == 71
    with closing(connect(site.database)) as conn:
        instruments.rename(conn, orchid, name)
        conn.commit()

    page.goto(f"{site.url}/instruments/{orchid}/expire")
    expect(page.get_by_label("Expiry date")).to_be_visible()
    _no_sideways_scroll(page)
    page.get_by_role("button", name="Mark as expired").click()
    expect(page.get_by_text("Marked as expired.")).to_be_visible()

    page.goto(f"{site.url}/instruments/{orchid}/unexpire")
    expect(page.get_by_text("This puts back")).to_be_visible()
    _no_sideways_scroll(page)

    page.goto(f"{site.url}/transactions?instrument={orchid}")
    page.locator("a.ledger-row", has_text="at no value").click()
    expect(page.get_by_role("link", name=f"Open {name}")).to_be_visible()
    _no_sideways_scroll(page)


def test_mark_as_expired_and_undo_on_a_phone(page: Page, site: Site) -> None:
    page.set_viewport_size(NARROW)
    log_in(page, site)
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on(
        "console",
        lambda m: errors.append(m.text) if m.type == "error" else None,
    )
    orchid = site.instrument_id("SGD", "Orchid Bank")
    before = site.transaction_count()
    page.goto(f"{site.url}/instruments/{orchid}")

    # Each destination is waited for by something of its own before measuring.
    page.get_by_role("link", name="Mark as expired").click()
    expect(page.get_by_label("Expiry date")).to_be_visible()
    _no_sideways_scroll(page)
    page.get_by_role("button", name="Mark as expired").click()

    expect(page.get_by_text("Marked as expired.")).to_be_visible()
    expect(page.locator(".tag", has_text=re.compile("^expired "))).to_be_visible()
    expect(page.get_by_text("at no value")).to_be_visible()
    _no_sideways_scroll(page)
    assert site.transaction_count() == before + 1

    page.goto(f"{site.url}/holdings/SGD?closed=1")
    expect(page.locator(".holding-row .tag", has_text="expired")).to_be_visible()
    _no_sideways_scroll(page)

    page.goto(f"{site.url}/transactions?instrument={orchid}")
    row = page.locator("a.ledger-row", has_text="at no value")
    expect(row).to_be_visible()
    _no_sideways_scroll(page)
    row.click()
    expect(page.get_by_role("heading", name="Expiry entry")).to_be_visible()
    _no_sideways_scroll(page)
    page.get_by_role("link", name="Open Orchid Bank").click()

    page.get_by_role("link", name="Undo expiry").click()
    expect(page.get_by_text("This puts back")).to_be_visible()
    _no_sideways_scroll(page)
    page.get_by_role("button", name="Undo expiry").click()

    expect(page.get_by_text("Expiry undone.")).to_be_visible()
    expect(page.get_by_role("link", name="Mark as expired")).to_be_visible()
    _no_sideways_scroll(page)
    assert site.transaction_count() == before
    assert errors == []
