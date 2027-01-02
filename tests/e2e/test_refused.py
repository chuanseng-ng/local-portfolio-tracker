"""What a visitor from another computer sees when only this one may connect."""

import threading
from collections.abc import Iterator
from typing import Any

import pytest
from flask import Flask
from playwright.sync_api import Page, expect
from tests.e2e.conftest import DESKTOP, NARROW, PHONE
from werkzeug.serving import make_server

from main import create_app
from setup.config import Config

pytestmark = pytest.mark.e2e


@pytest.fixture
def refusing_url(config: Config) -> Iterator[str]:
    """The app, told that every request comes from elsewhere."""
    app: Flask = create_app(config)
    served = app.wsgi_app

    def from_afar(environ: Any, start_response: Any) -> Any:
        return served(environ | {"REMOTE_ADDR": "10.0.0.5"}, start_response)

    server = make_server("127.0.0.1", 0, from_afar, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    thread.join()
    server.server_close()


@pytest.mark.parametrize("viewport", [DESKTOP, PHONE, NARROW])
def test_the_refused_page_is_a_centred_sheet_on_paper(
    page: Page, refusing_url: str, viewport: Any
) -> None:
    page.set_viewport_size(viewport)
    refused: list[str] = []
    page.on(
        "console",
        lambda m: refused.append(m.text) if "Security Policy" in m.text else None,
    )
    asked: list[str] = []
    page.on("request", lambda request: asked.append(request.url))

    response = page.goto(f"{refusing_url}/")

    assert response is not None
    assert response.status == 403
    expect(page.locator("body")).to_have_css("background-color", "rgb(238, 243, 236)")
    edge = page.locator("main > table")
    expect(edge.locator("table")).to_have_css("background-color", "rgb(255, 255, 255)")
    box = edge.bounding_box()
    assert box is not None
    assert box["width"] <= min(viewport["width"], 400)
    assert box["x"] == pytest.approx((viewport["width"] - box["width"]) / 2, abs=1)
    assert page.evaluate("document.documentElement.scrollWidth") <= viewport["width"]
    # Only the page, and perhaps the browser's own wish for an icon.
    assert [url for url in asked if not url.endswith("/favicon.ico")] == [
        f"{refusing_url}/"
    ]
    assert refused == []
