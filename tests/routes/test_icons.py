"""The app's icons and web manifest."""

import re
import struct

import pytest
from flask.testing import FlaskClient

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def png_size(data: bytes) -> tuple[int, int]:
    assert data.startswith(PNG_SIGNATURE)
    width, height = struct.unpack(">II", data[16:24])
    return width, height


def test_favicon_ico_is_served_without_a_login(client: FlaskClient) -> None:
    response = client.get("/favicon.ico")
    assert response.status_code == 200
    assert png_size(response.data) == (32, 32)
    response.close()


@pytest.mark.parametrize(
    ("name", "size"),
    [
        ("icon-32.png", 32),
        ("icon-192.png", 192),
        ("icon-512.png", 512),
        ("apple-touch-icon.png", 180),
    ],
)
def test_png_icons_have_their_stated_size(
    client: FlaskClient, name: str, size: int
) -> None:
    response = client.get(f"/static/icons/{name}")
    assert png_size(response.data) == (size, size)
    response.close()


def test_pages_link_the_icons_and_the_manifest(client: FlaskClient) -> None:
    html = client.get("/login").text
    links = dict(
        (rel, href)
        for rel, href in re.findall(r'<link rel="([a-z-]+)"[^>]*? href="([^"]+)"', html)
    )
    assert links["manifest"] == "/static/site.webmanifest"
    assert links["apple-touch-icon"] == "/static/icons/apple-touch-icon.png"
    for href in re.findall(r'<link rel="icon"[^>]*? href="([^"]+)"', html):
        response = client.get(href)
        assert response.status_code == 200, href
        response.close()


def test_manifest_can_be_installed(client: FlaskClient) -> None:
    response = client.get("/static/site.webmanifest")
    assert response.mimetype == "application/manifest+json"
    manifest = response.get_json(force=True)
    response.close()
    assert manifest["start_url"] == "/"
    assert manifest["display"] == "standalone"
    sizes = {icon["sizes"] for icon in manifest["icons"]}
    assert {"192x192", "512x512"} <= sizes
    for icon in manifest["icons"]:
        served = client.get(icon["src"])
        assert served.status_code == 200, icon["src"]
        served.close()
