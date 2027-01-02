"""The summary's "Everything together" block in a browser. Figures invented."""

from contextlib import closing
from datetime import timedelta
from decimal import Decimal

from playwright.sync_api import Page, expect
from tests.conftest import today
from tests.e2e.conftest import DESKTOP, NARROW, Site, log_in

from domain.cash import CashEntry
from repository import cash_entries, other_assets
from repository.other_assets import RetirementBalance, UnlistedFund
from setup.db import connect


def fill(site: Site) -> None:
    """Eight figures in every row, overdrawn cash, a fund left out and old dates."""
    old = today() - timedelta(days=200)
    with closing(connect(site.database)) as conn:
        conn.execute(
            "DELETE FROM transactions WHERE instrument_id IN "
            "(SELECT id FROM instruments WHERE market_code = 'TWD')"
        )
        conn.execute("DELETE FROM fx_rates WHERE pair = 'TWD-SGD'")
        for name, currency in (("Harbour Growth Fund", "SGD"), ("Maple Note", "TWD")):
            other_assets.add_fund(
                conn,
                UnlistedFund(
                    None,
                    name,
                    currency,
                    Decimal("12345678.90"),
                    Decimal("87654321.00"),
                    None,
                    old,
                ),
            )
        other_assets.add_balance(
            conn,
            RetirementBalance(None, "SRS", Decimal("98765432.10"), None, old),
        )
        cash_entries.add(
            conn,
            CashEntry(
                None, today(), "Outflow", "Money Withdrawal", Decimal("99999999.99")
            ),
        )
        conn.commit()


def test_the_block_fits_and_its_rows_lead_to_their_pages(
    page: Page, site: Site
) -> None:
    log_in(page, site)
    site.holdings_only()
    fill(site)
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on(
        "console",
        lambda m: errors.append(m.text) if m.type == "error" else None,
    )
    for size in (NARROW, DESKTOP):
        page.set_viewport_size(size)
        page.goto(f"{site.url}/")
        expect(page.get_by_role("heading", name="Everything together")).to_be_visible()
        page.wait_for_load_state("networkidle")
        assert page.evaluate("document.documentElement.scrollWidth") <= size["width"]
        for row in page.locator("a.together-row").all():
            box = row.bounding_box()
            assert box
            assert box["height"] >= 44

    page.set_viewport_size(NARROW)
    for label, path in (
        ("Holdings", "/holdings/SGD"),
        ("Other holdings", "/other-assets#unlisted"),
        ("Cash", "/cash"),
        ("CPF and SRS", "/other-assets#cpf"),
    ):
        page.goto(f"{site.url}/")
        page.locator("a.together-row").filter(has_text=label).first.click()
        page.wait_for_url(site.url + path)
    assert errors == []
