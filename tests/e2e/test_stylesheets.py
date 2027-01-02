"""A page read while one of its stylesheets is still on the way.

Bootstrap's own rules give some fields a ``data:`` picture, which the content
policy refuses. The app's rules replace those pictures, so Bootstrap's must
never be in force without them.
"""

import re

import pytest
from playwright.sync_api import Page, Route, expect
from tests.e2e.conftest import Site, log_in

pytestmark = pytest.mark.e2e

_WATCH_POLICY = """
window.refused = [];
document.addEventListener("securitypolicyviolation",
    (event) => window.refused.push(event.blockedURI));
"""

# Working out each element's picture and size is what asks for the pictures.
_READ_LAYOUT = """
() => [...document.querySelectorAll("*")].forEach(
    (element) => [getComputedStyle(element).backgroundImage, element.offsetWidth])
"""


@pytest.mark.parametrize("late", ["app.css", "bootstrap.min.css"])
@pytest.mark.parametrize("path", ["/transactions/new", "/cash/new"])
def test_a_late_stylesheet_refuses_nothing(
    page: Page, site: Site, path: str, late: str
) -> None:
    log_in(page, site)
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on(
        "console",
        lambda m: errors.append(m.text) if m.type == "error" else None,
    )
    page.add_init_script(_WATCH_POLICY)
    held: list[Route] = []
    page.route(f"**/{late}", held.append)

    page.goto(site.url + path, wait_until="commit")
    page.locator("select").first.wait_for(state="attached")
    # Time for the other stylesheets to arrive, and for anything they ask for
    # to be refused.
    for _ in range(2):
        page.wait_for_timeout(500)
        page.evaluate(_READ_LAYOUT)
    assert held, f"{late} was never asked for"
    assert page.evaluate("window.refused") == []
    assert errors == []

    for route in held:
        route.continue_()
    page.wait_for_load_state("load")
    page.evaluate(_READ_LAYOUT)
    # Both stylesheets are in: the field has the app's own arrow.
    expect(page.locator("select.form-select").first).to_have_css(
        "background-image", re.compile(r"/static/icons/ui/chevron-down\.svg")
    )
    assert page.evaluate("window.refused") == []
    assert errors == []
