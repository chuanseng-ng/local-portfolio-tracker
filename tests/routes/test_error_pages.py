"""The pages shown instead of the one asked for."""

import re
from typing import NoReturn

import pytest
from flask import Flask, Response, abort
from flask.testing import FlaskClient
from werkzeug.test import TestResponse

from setup.security_headers import build_csp

REMOTE = {"REMOTE_ADDR": "10.0.0.5"}


def _csp_without_nonce(response: TestResponse) -> str:
    return re.sub(
        r"'nonce-[^']+'", "'nonce-N'", response.headers["Content-Security-Policy"]
    )


def _assert_usual_headers(response: TestResponse) -> None:
    assert _csp_without_nonce(response) == build_csp("N")
    assert response.headers["X-Frame-Options"] == "DENY"
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["Cache-Control"] == "no-store"


@pytest.mark.parametrize(
    "path",
    ["/", "/login", "/healthz", "/holdings/SGD", "/nothing", "/static/css/app.css"],
)
def test_a_refused_visitor_gets_one_plain_page_everywhere(
    client: FlaskClient, path: str
) -> None:
    response = client.get(path, environ_base=REMOTE)
    assert response.status_code == 403
    assert response.mimetype == "text/html"
    assert "This page is not available from here" in response.text
    assert "open it on the computer that runs it" in response.text
    _assert_usual_headers(response)
    assert "Set-Cookie" not in response.headers


def test_the_refused_page_gives_a_stranger_nothing(client: FlaskClient) -> None:
    body = client.get(
        "/transactions?q=probe",
        environ_base=REMOTE,
        headers={"Host": "probe.example", "X-Forwarded-For": "203.0.113.9"},
    ).text
    for private in ("PORTFOLIO_", "10.0.0.5", "203.0.113.9", "probe", "csrf"):
        assert private not in body
    # Nothing to follow or fetch: everything here is refused to this visitor.
    assert not re.findall(r"<(?:a|link|script|img|form)\b|\b(?:href|src)=", body)


def test_the_refused_page_is_dressed_without_any_stylesheet(
    client: FlaskClient,
) -> None:
    body = client.get("/", environ_base=REMOTE).text
    # Static files are refused too, and the policy refuses inline styles.
    assert "<style" not in body
    assert not re.search(r"\sstyle=", body)
    assert 'bgcolor="#EEF3EC"' in body  # the app's paper
    assert 'bgcolor="#FFFFFF"' in body  # on it, a sheet


def _fail() -> NoReturn:
    raise RuntimeError("secret detail in /srv/data")


def _assert_app_page(response: TestResponse, heading: str) -> None:
    assert heading in response.text
    assert "css/app.css" in response.text
    assert 'class="sheet sheet-small"' in response.text
    _assert_usual_headers(response)


def test_a_failure_is_in_the_app_s_look_and_says_nothing_of_the_cause(
    app: Flask, auth_client: FlaskClient
) -> None:
    app.config["PROPAGATE_EXCEPTIONS"] = False  # as when served
    app.view_functions["summary.summary"] = _fail
    response = auth_client.get("/")
    assert response.status_code == 500
    _assert_app_page(response, "Something went wrong")
    for detail in ("secret detail", "RuntimeError", "Traceback"):
        assert detail not in response.text


def test_a_failure_before_login_shows_no_navigation(
    app: Flask, client: FlaskClient
) -> None:
    app.config["PROPAGATE_EXCEPTIONS"] = False
    app.view_functions["health.healthz"] = _fail
    response = client.get("/healthz")
    assert response.status_code == 500
    _assert_app_page(response, "Something went wrong")
    assert "bottom-nav" not in response.text
    assert 'id="add-transaction"' not in response.text


def test_a_request_the_app_cannot_read(app: Flask, auth_client: FlaskClient) -> None:
    def bad() -> Response:
        abort(400)

    app.view_functions["summary.summary"] = bad
    response = auth_client.get("/")
    assert response.status_code == 400
    _assert_app_page(response, "That request could not be read")


def test_a_wrong_method(auth_client: FlaskClient) -> None:
    response = auth_client.delete("/transactions")
    assert response.status_code == 405
    assert "GET" in response.headers["Allow"]
    _assert_app_page(response, "That cannot be done here")


def test_a_form_that_is_too_large(auth_client: FlaskClient) -> None:
    response = auth_client.post("/login", data={"username": "x" * (2 * 1024 * 1024)})
    assert response.status_code == 413
    _assert_app_page(response, "That was too large to send")
