import re
from dataclasses import replace
from pathlib import Path

import pytest
from flask import Flask
from flask.testing import FlaskClient
from tests.conftest import PASSWORD, USERNAME

from main import create_app
from setup.auth import LoginLimiter
from setup.config import Config

GOOD = {"username": USERNAME, "password": PASSWORD}
BAD = {"username": USERNAME, "password": "wrong"}


def test_pages_redirect_to_login(client: FlaskClient) -> None:
    assert client.get("/").headers["Location"].startswith("/login")


def test_unknown_paths_also_require_login(client: FlaskClient) -> None:
    assert client.get("/nothing-here").headers["Location"].startswith("/login")


def test_static_files_are_public(client: FlaskClient) -> None:
    with client.get("/static/css/app.css") as response:
        assert response.status_code == 200


def test_login_success_and_logout(client: FlaskClient) -> None:
    response = client.post("/login", data=GOOD)
    assert response.status_code == 302
    assert response.headers["Location"] == "/"
    assert client.get("/").status_code == 200
    response = client.post("/logout")
    assert response.headers["Location"] == "/login"
    assert client.get("/").status_code == 302


def test_logout_needs_post(auth_client: FlaskClient) -> None:
    assert auth_client.get("/logout").status_code == 405


def test_login_returns_to_the_requested_page(client: FlaskClient) -> None:
    response = client.post("/login?next=/transactions", data=GOOD)
    assert response.headers["Location"] == "/transactions"


@pytest.mark.parametrize(
    "target", ["https://example.com/", "//example.com", "/\\example.com", "/\t/x"]
)
def test_login_ignores_offsite_next(client: FlaskClient, target: str) -> None:
    response = client.post("/login", query_string={"next": target}, data=GOOD)
    assert response.headers["Location"] == "/"


@pytest.mark.parametrize(
    "data", [BAD, {"username": "someone", "password": PASSWORD}, {}]
)
def test_login_wrong_password_shows_error(
    client: FlaskClient, data: dict[str, str]
) -> None:
    response = client.post("/login", data=data)
    assert response.status_code == 200
    assert "Wrong username or password" in response.text
    assert client.get("/").status_code == 302


def test_lockout_after_5_failures(client: FlaskClient) -> None:
    for _ in range(5):
        assert client.post("/login", data=BAD).status_code == 200
    response = client.post("/login", data=GOOD)
    assert response.status_code == 429
    assert "Too many attempts" in response.text
    other = client.post(
        "/login", data=GOOD, environ_base={"REMOTE_ADDR": "::1"}
    ).status_code
    assert other == 302


def test_lockout_expires_after_15_minutes() -> None:
    now = [0]
    limiter = LoginLimiter(clock=lambda: now[0])
    for _ in range(5):
        assert limiter.register_attempt("a")
    now[0] = 15 * 60 * 10**9 - 1
    assert not limiter.register_attempt("a")
    now[0] = 15 * 60 * 10**9
    assert limiter.register_attempt("a")


def test_successful_login_clears_failures(client: FlaskClient) -> None:
    for _ in range(4):
        client.post("/login", data=BAD)
    assert client.post("/login", data=GOOD).status_code == 302
    assert client.post("/login", data=BAD).status_code == 200


def test_post_without_csrf_is_rejected(csrf_app: Flask) -> None:
    assert csrf_app.test_client().post("/login", data=GOOD).status_code == 400


def test_login_with_csrf_token_works(csrf_app: Flask) -> None:
    client = csrf_app.test_client()
    page = client.get("/login").text
    match = re.search(r'name="csrf_token" value="([^"]+)"', page)
    assert match
    response = client.post("/login", data={**GOOD, "csrf_token": match[1]})
    assert response.status_code == 302


def test_remote_address_refused_unless_allowed(app: Flask, config: Config) -> None:
    remote = {"REMOTE_ADDR": "10.0.0.5"}
    client = app.test_client()
    assert client.get("/login", environ_base=remote).status_code == 403
    assert client.get("/healthz", environ_base=remote).status_code == 403
    allowed = create_app(replace(config, allow_remote=True)).test_client()
    assert allowed.get("/login", environ_base=remote).status_code == 200


def test_session_cookie_flags(config: Config) -> None:
    app = create_app(replace(config, secure_cookies=True))
    app.config.update(WTF_CSRF_ENABLED=False)
    response = app.test_client().post("/login", data=GOOD)
    cookie = response.headers["Set-Cookie"]
    assert cookie.startswith("portfolio_session=")
    for flag in ("HttpOnly", "SameSite=Lax", "Secure"):
        assert flag in cookie


def test_csp_has_no_external_hosts(auth_client: FlaskClient) -> None:
    csp = auth_client.get("/").headers["Content-Security-Policy"]
    assert "default-src 'self'" in csp
    assert "http" not in csp
    assert "data:" not in csp
    assert "unsafe" not in csp


def test_security_headers(auth_client: FlaskClient) -> None:
    headers = auth_client.get("/").headers
    assert headers["X-Frame-Options"] == "DENY"
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert headers["Cache-Control"] == "no-store"


def test_base_template_links_only_local_assets(auth_client: FlaskClient) -> None:
    body = auth_client.get("/").text
    assert "//cdn" not in body
    assert "fonts.googleapis" not in body
    targets = re.findall(r'<(?:link|script)\b[^>]*?(?:href|src)="([^"]+)"', body)
    assert targets
    for target in targets:
        assert target.startswith("/static/")
        with auth_client.get(target) as response:
            assert response.status_code == 200, target


def test_base_template_shell(auth_client: FlaskClient) -> None:
    body = auth_client.get("/").text
    for label in ("Summary", "Holdings", "Transactions", "More"):
        assert label in body
    for marker in (
        'id="hide-amounts-toggle"',
        'id="theme-toggle"',
        'id="add-transaction"',
        'action="/logout"',
    ):
        assert marker in body


def test_login_page_has_no_app_navigation(client: FlaskClient) -> None:
    body = client.get("/login").text
    assert 'id="add-transaction"' not in body
    assert 'id="theme-toggle"' in body


STATIC = Path(__file__).resolve().parents[2] / "src" / "static"


def _data_url_rules(css: str) -> set[tuple[str, str]]:
    """(selector, property) pairs whose value is an embedded data: image."""
    found = set()
    for rule in re.finditer(r"([^{}]+)\{([^{}]*)\}", css):
        for prop in re.findall(r'([\w-]+):url\("?data:', rule[2]):
            found.add((" ".join(rule[1].split()), prop))
    return found


def test_bootstrap_data_icons_are_overridden_with_local_files() -> None:
    vendor = (STATIC / "vendor/bootstrap/bootstrap.min.css").read_text()
    app_css = (STATIC / "css/app.css").read_text()
    app_css = re.sub(r"/\*.*?\*/", "", app_css, flags=re.S)
    overridden = set()
    for rule in re.finditer(r"([^{}]+)\{([^{}]*)\}", app_css):
        selector = ",".join(part.strip() for part in rule[1].split(","))
        for prop, url in re.findall(r'([\w-]+):\s*url\("([^"]+)"\)', rule[2]):
            if url.startswith("../icons/ui/"):
                assert (STATIC / "css" / url).is_file(), url
                overridden.add((selector, prop))
    required = _data_url_rules(vendor)
    assert required
    assert required - overridden == set()


def test_stylesheet_and_icons_are_local_only() -> None:
    app_css = (STATIC / "css/app.css").read_text()
    assert "data:" not in app_css
    assert "http" not in app_css
    for url in re.findall(r'url\("([^"]+)"\)', app_css):
        assert (STATIC / "css" / url).is_file(), url
