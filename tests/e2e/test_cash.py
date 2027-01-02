"""The cash ledger in a browser."""

from playwright.sync_api import Page, expect
from tests.e2e.conftest import DESKTOP, NARROW, Site, log_in


def _no_sideways_scroll(page: Page) -> None:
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


def test_add_an_entry_on_a_phone(page: Page, site: Site) -> None:
    page.set_viewport_size(NARROW)
    log_in(page, site)
    errors = _watch(page)
    page.locator(".bottom-nav").get_by_role("button", name="More").click()
    page.locator(".bottom-nav").get_by_role("link", name="Cash").click()
    expect(page.get_by_text("No cash entries yet.")).to_be_visible()
    _no_sideways_scroll(page)
    page.get_by_role("link", name="Add a cash entry").click()

    what = page.get_by_label("What for")
    # Only the chosen direction's are offered, without repeating it.
    assert "Dividend income" in what.locator("option").all_inner_texts()
    assert "Purchase of asset" not in what.locator("option").all_inner_texts()
    page.get_by_text("Money out", exact=True).click()
    expect(page.get_by_label("Money out")).to_be_checked()
    assert what.locator("option").all_inner_texts() == [
        "Choose…",
        "Money withdrawal",
        "Purchase of asset",
    ]
    what.select_option(label="Money withdrawal")
    page.get_by_label("Amount (S$)").fill("1234567.5")
    page.get_by_label("Related asset").fill("Q" * 80)
    page.get_by_label("Remarks").fill("Z" * 200)
    _no_sideways_scroll(page)
    page.get_by_role("button", name="Save entry").click()

    expect(page.get_by_text("Entry saved.")).to_be_visible()
    expect(
        page.get_by_text("Your cash ledger is S$ 1,234,567.50 overdrawn.")
    ).to_be_visible()
    _no_sideways_scroll(page)

    # Each page is waited for: until its last stylesheet is in, it is only
    # Bootstrap's, which is wider and asks for pictures the policy refuses.
    page.locator("a.ledger-row").click()
    page.wait_for_url("**/edit")
    _no_sideways_scroll(page)
    page.get_by_role("link", name="Delete this entry").click()
    page.wait_for_url("**/delete")
    _no_sideways_scroll(page)
    page.get_by_role("button", name="Delete entry").click()
    page.get_by_role("button", name="Undo").click()
    expect(page.get_by_text("Undone.")).to_be_visible()
    expect(page.locator("a.ledger-row")).to_have_count(1)
    assert errors == []


def test_a_choice_survives_a_refused_save(page: Page, site: Site) -> None:
    log_in(page, site)
    page.goto(f"{site.url}/cash/new")
    page.get_by_text("Money out", exact=True).click()
    page.get_by_label("What for").select_option(label="Purchase of asset")
    page.get_by_role("button", name="Save entry").click()
    expect(
        page.get_by_text("Enter the amount as a number, such as 1000.50.")
    ).to_be_visible()
    expect(page.get_by_label("Money out")).to_be_checked()
    expect(page.get_by_label("What for")).to_have_value("Purchase of Asset")


def test_cash_is_in_the_top_bar(page: Page, site: Site) -> None:
    page.set_viewport_size(DESKTOP)
    log_in(page, site)
    page.locator(".top-nav").get_by_role("link", name="Cash").click()
    expect(page).to_have_url(f"{site.url}/cash")
    for width in (768, 900, 1280):
        page.set_viewport_size({"width": width, "height": 800})
        _no_sideways_scroll(page)
