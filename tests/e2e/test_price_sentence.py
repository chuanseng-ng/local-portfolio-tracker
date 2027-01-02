"""The sentence about the price in use, on a narrow phone."""

from contextlib import closing
from datetime import timedelta
from decimal import Decimal

from playwright.sync_api import Page, expect
from tests.conftest import today
from tests.e2e.conftest import NARROW, Site, log_in

from repository import prices
from setup.db import connect


def test_the_price_sentence_fits_a_narrow_phone(page: Page, site: Site) -> None:
    orchid = site.instrument_id("SGD", "Orchid Bank")
    with closing(connect(site.database)) as conn:
        prices.set_price(conn, orchid, today(), Decimal("12345.6789"), "feed")
        conn.execute(
            "UPDATE instruments SET manual_price = '98765.4321',"
            " manual_price_date = ? WHERE id = ?",
            ((today() - timedelta(days=30)).isoformat(), orchid),
        )
        conn.commit()
    page.set_viewport_size(NARROW)
    log_in(page, site)
    page.goto(f"{site.url}/instruments/{orchid}")
    sentence = page.locator(".price-in-use")
    expect(sentence).to_be_visible()
    expect(sentence).to_contain_text("is older and is not used")
    assert page.evaluate("document.documentElement.scrollWidth") <= NARROW["width"]
