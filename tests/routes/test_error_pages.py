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
    text = " ".join(response.text.split())
    assert "This page is not available from this device" in text
    assert (
        "If this portfolio is yours, access from other devices is turned on where "
        "the app is set up." in text
    )
    assert "The setup guide explains how." in text
    # Not true of a container, which refuses its own computer too.
    assert "open it on the computer that runs it" not in text
    _assert_usual_headers(response)
    assert "Set-Cookie" not in response.headers


def test_each_refusal_is_logged_with_the_setting_to_change(
    client: FlaskClient, caplog: pytest.LogCaptureFixture
) -> None:
    for path in ("/transactions?q=probe", "/"):
        client.get(path, environ_base=REMOTE, headers={"Host": "probe.example"})
    lines = [r for r in caplog.records if "Refused" in r.getMessage()]
    assert [r.levelname for r in lines] == ["WARNING", "WARNING"]
    for record in lines:
        assert "PORTFOLIO_ALLOW_REMOTE=true" in record.getMessage()
        # Nothing of the visitor or of what was asked for.
        for private in ("10.0.0.5", "probe", "transactions"):
            assert private not in record.getMessage()


def test_nothing_is_logged_for_a_request_that_is_answered(
    client: FlaskClient, caplog: pytest.LogCaptureFixture
) -> None:
    client.get("/healthz")
    assert "Refused" not in caplog.text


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


def test_a_failure_to_draw_the_error_page_still_answers(
    app: Flask,
    auth_client: FlaskClient,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    def broken(*_args: object, **_kwargs: object) -> NoReturn:
        raise RuntimeError("secret detail in the template")

    app.config["PROPAGATE_EXCEPTIONS"] = False
    app.view_functions["summary.summary"] = _fail
    monkeypatch.setattr("routes.errors.render_template", broken)
    response = auth_client.get("/")
    assert response.status_code == 500
    assert response.mimetype == "text/html"
    assert "Something went wrong" in response.text
    for detail in ("secret detail", "RuntimeError", "Traceback", "css/app.css"):
        assert detail not in response.text
    _assert_usual_headers(response)
    assert "Drawing the error page failed: RuntimeError" in caplog.text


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
