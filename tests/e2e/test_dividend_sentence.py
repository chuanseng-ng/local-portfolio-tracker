"""The sentence about the yearly dividend, on a narrow phone."""

from contextlib import closing
from datetime import timedelta

from playwright.sync_api import Page, expect
from tests.conftest import today
from tests.e2e.conftest import NARROW, Site, log_in

from setup.db import connect


def test_the_dividend_sentence_fits_a_narrow_phone(page: Page, site: Site) -> None:
    orchid = site.instrument_id("SGD", "Orchid Bank")
    with closing(connect(site.database)) as conn:
        conn.execute(
            "UPDATE instruments SET annual_dividend_per_unit = '98765.4321',"
            " dividend_date = ?, feed_dividend = '12345.6789',"
            " feed_dividend_date = ?, feed_dividend_count = 12,"
            " feed_dividend_checked = ? WHERE id = ?",
            (
                today().isoformat(),
                (today() - timedelta(days=40)).isoformat(),
                today().isoformat(),
                orchid,
            ),
        )
        conn.commit()
    page.set_viewport_size(NARROW)
    log_in(page, site)
    page.goto(f"{site.url}/instruments/{orchid}")
    sentence = page.locator(".dividend-in-use")
    expect(sentence).to_be_visible()
    expect(sentence).to_contain_text("from 12 payments")
    assert page.evaluate("document.documentElement.scrollWidth") <= NARROW["width"]
