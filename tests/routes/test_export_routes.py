"""The export page and the two downloads."""

import io
import re
import sqlite3
import threading
import time
import zipfile
from collections.abc import Callable, Sequence
from datetime import datetime

import pytest
from flask import Flask
from flask.testing import FlaskClient
from openpyxl import load_workbook
from tests.conftest import PASSWORD, USERNAME, today
from tests.routes.conftest import Portfolio

from export import service
from export.archive import to_zip
from export.model import Sheet
from routes import export_routes

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
PATHS = ("/export", "/export/portfolio.xlsx", "/export/portfolio.zip")


@pytest.mark.parametrize("path", PATHS)
def test_logged_out_visitors_are_sent_to_log_in(client: FlaskClient, path: str) -> None:
    response = client.get(path)
    assert response.status_code == 302
    assert response.headers["Location"].startswith("/login")
    assert "attachment" not in response.headers.get("Content-Disposition", "")


@pytest.mark.parametrize("path", PATHS)
def test_other_computers_are_refused(auth_client: FlaskClient, path: str) -> None:
    far = {"REMOTE_ADDR": "192.0.2.7"}
    assert auth_client.get(path, environ_base=far).status_code == 403
    if path != "/export":
        assert auth_client.post(path, environ_base=far).status_code == 403


@pytest.mark.parametrize(
    ("path", "ending", "mimetype"),
    [
        ("/export/portfolio.xlsx", "xlsx", XLSX),
        ("/export/portfolio.zip", "zip", "application/zip"),
    ],
)
def test_a_download_is_an_attachment_that_is_not_kept(
    auth_client: FlaskClient, path: str, ending: str, mimetype: str
) -> None:
    response = auth_client.post(path)
    assert response.status_code == 200
    assert response.headers["Content-Type"] == mimetype
    assert response.headers["Content-Disposition"] == (
        f"attachment; filename=portfolio-export-{today().isoformat()}.{ending}"
    )
    assert response.headers["Cache-Control"] == "no-store"
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert int(response.headers["Content-Length"]) == len(response.data)


def test_the_files_hold_the_data(
    auth_client: FlaskClient, two_markets: Portfolio
) -> None:
    book = load_workbook(io.BytesIO(auth_client.post("/export/portfolio.xlsx").data))
    names = [row[1] for row in book["Instruments"].iter_rows(values_only=True)]
    assert names == ["Name", "Orchid Bank", "Cobalt Cloud"]
    data = auth_client.post("/export/portfolio.zip").data
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        assert b"Cobalt Cloud" in archive.read("instruments.csv")


def test_no_password_hash_or_key_is_in_a_file(
    app: Flask, auth_client: FlaskClient, two_markets: Portfolio
) -> None:
    config = app.extensions["portfolio_config"]
    data = auth_client.post("/export/portfolio.zip").data
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        everything = b"".join(archive.read(name) for name in archive.namelist())
    assert config.admin_password_hash.encode() not in everything
    assert config.secret_key.encode() not in everything


@pytest.mark.parametrize("path", PATHS[1:])
def test_a_link_to_a_file_goes_to_the_page(auth_client: FlaskClient, path: str) -> None:
    response = auth_client.get(path)
    assert response.status_code == 302
    assert response.headers["Location"] == "/export"
    assert "Content-Disposition" not in response.headers


def _log_in_with_token(app: Flask) -> tuple[FlaskClient, str]:
    client = app.test_client()
    token = _token(client, "/login")
    client.post(
        "/login",
        data={"username": USERNAME, "password": PASSWORD, "csrf_token": token},
    )
    return client, _token(client, "/export")


def _token(client: FlaskClient, path: str) -> str:
    found = re.search(r'name="csrf_token" value="([^"]+)"', client.get(path).text)
    assert found
    return found[1]


@pytest.mark.parametrize("path", PATHS[1:])
def test_a_download_needs_the_pages_token(csrf_app: Flask, path: str) -> None:
    client, token = _log_in_with_token(csrf_app)
    for data in ({}, {"csrf_token": "stale"}):
        response = client.post(path, data=data)
        assert response.status_code == 400
        assert "That did not go through" in response.text
        assert "Content-Disposition" not in response.headers
    response = client.post(path, data={"csrf_token": token})
    assert response.status_code == 200
    assert response.headers["Content-Disposition"].startswith("attachment;")


@pytest.mark.parametrize("path", PATHS[1:])
def test_an_expired_session_ends_on_the_page_not_on_a_file(
    csrf_app: Flask, path: str
) -> None:
    client, token = _log_in_with_token(csrf_app)
    client.delete_cookie("portfolio_session")
    response = client.post(path, data={"csrf_token": token}, follow_redirects=True)
    assert response.request.path == "/login"
    assert response.request.args["next"] == "/export"
    token = _token(client, "/login")
    response = client.post(
        "/login?next=%2Fexport",
        data={"username": USERNAME, "password": PASSWORD, "csrf_token": token},
        follow_redirects=True,
    )
    assert response.request.path == "/export"
    assert "Content-Disposition" not in response.headers


def _post_both_at_once(app: Flask) -> list[int]:
    statuses: list[int] = []

    def download(path: str) -> None:
        client = app.test_client()
        client.post("/login", data={"username": USERNAME, "password": PASSWORD})
        statuses.append(client.post(path).status_code)

    threads = [threading.Thread(target=download, args=(path,)) for path in PATHS[1:]]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    return statuses


def test_two_exports_do_not_overlap(
    app: Flask, monkeypatch: pytest.MonkeyPatch
) -> None:
    running: list[int] = [0]
    most: list[int] = [0]
    read = service.collect

    def started(conn: sqlite3.Connection, now: datetime) -> list[Sheet]:
        running[0] += 1
        most[0] = max(most[0], running[0])
        # Long enough for the other request to arrive.
        time.sleep(0.3)
        return read(conn, now)

    def finishing(write: Callable[..., bytes]) -> Callable[..., bytes]:
        def wrapped(sheets: Sequence[Sheet]) -> bytes:
            data = write(sheets)
            running[0] -= 1
            return data

        return wrapped

    monkeypatch.setattr(service, "collect", started)
    for name in ("to_xlsx", "to_zip"):
        writer = getattr(export_routes, name)
        monkeypatch.setattr(export_routes, name, finishing(writer))
    assert _post_both_at_once(app) == [200, 200]
    assert most == [1]
    assert running == [0]


def test_a_second_export_gives_up_waiting_and_says_why(
    app: Flask, auth_client: FlaskClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    writing, carry_on = threading.Event(), threading.Event()
    write = to_zip

    def slow(sheets: Sequence[Sheet]) -> bytes:
        writing.set()
        assert carry_on.wait(30)
        return write(sheets)

    monkeypatch.setattr(export_routes, "to_zip", slow)
    monkeypatch.setattr(service, "WAIT_SECONDS", 0.05)
    first = app.test_client()
    first.post("/login", data={"username": USERNAME, "password": PASSWORD})
    statuses: list[int] = []
    thread = threading.Thread(
        target=lambda: statuses.append(first.post(PATHS[2]).status_code)
    )
    thread.start()
    assert writing.wait(30)
    response = auth_client.post(PATHS[1])
    carry_on.set()
    thread.join(30)
    assert response.status_code == 503
    assert "Another export is still running. Try again in a moment." in response.text
    assert response.headers["Retry-After"] == "5"
    assert "Content-Disposition" not in response.headers
    assert statuses == [200]


@pytest.mark.parametrize("path", PATHS[1:])
def test_an_export_waits_no_longer_than_the_set_time(
    auth_client: FlaskClient, monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    waits: list[float] = []

    class Lock:
        def acquire(self, timeout: float) -> bool:
            waits.append(timeout)
            return False

    monkeypatch.setattr(service, "_ONE_AT_A_TIME", Lock())
    monkeypatch.setattr(service, "WAIT_SECONDS", 1.25)
    assert auth_client.post(path).status_code == 503
    assert waits == [1.25]


def test_an_export_waits_for_one_that_ends_in_time(
    auth_client: FlaskClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(service, "WAIT_SECONDS", 30)
    assert service._ONE_AT_A_TIME.acquire(timeout=1)
    ending = threading.Timer(0.05, service._ONE_AT_A_TIME.release)
    ending.start()
    response = auth_client.post(PATHS[2])
    ending.join()
    assert response.status_code == 200
    assert "Retry-After" not in response.headers


def test_an_export_that_fails_does_not_block_the_next(
    auth_client: FlaskClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(_sheets: Sequence[Sheet]) -> bytes:
        raise OSError("no space left")

    monkeypatch.setattr(service, "WAIT_SECONDS", 0.05)
    with monkeypatch.context() as patch:
        patch.setattr(export_routes, "to_zip", broken)
        with pytest.raises(OSError, match="no space"):
            auth_client.post(PATHS[2])
    assert auth_client.post(PATHS[2]).status_code == 200


def test_the_page_says_what_is_not_in_the_files(auth_client: FlaskClient) -> None:
    page = " ".join(auth_client.get("/export").text.split())
    for words in ("undo", "logs of the price feed and the import", "settings"):
        assert words in page
    assert "password" in page


def test_the_page_says_which_format_to_open(auth_client: FlaskClient) -> None:
    page = " ".join(auth_client.get("/export").text.split())
    assert "To open it in a spreadsheet, take the workbook" in page
    assert "leading zeros" in page
    assert "CSV files are for other programs" in page


def test_the_page_says_what_an_export_holds(
    auth_client: FlaskClient, two_markets: Portfolio
) -> None:
    page = auth_client.get("/export").get_data(as_text=True)
    assert "2 instruments, 3 transactions, 0 cash entries" in page
    assert "0 days of history" in page
    assert "real figures" in page
    assert "cannot read it back" in page
    assert "docs/deployment.md" in page
    for path in PATHS[1:]:
        form = page.split(f'action="{path}"', 1)[1].split("</form>", 1)[0]
        assert 'name="csrf_token"' in form
        assert 'type="submit"' in form
        assert f'href="{path}"' not in page
    assert page.count('method="post" action="/export/') == 2


def test_the_page_of_an_empty_app(auth_client: FlaskClient) -> None:
    page = auth_client.get("/export").get_data(as_text=True)
    assert "Nothing is recorded yet" in page


def test_more_leads_to_the_page(auth_client: FlaskClient) -> None:
    page = auth_client.get("/export").get_data(as_text=True)
    assert 'href="/export"' in page
    assert "Import from spreadsheet" in page
