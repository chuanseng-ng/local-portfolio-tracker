"""The restore page: check a file, then confirm with the same file again."""

import hashlib
import io
import logging
import re
import sqlite3
import stat
import tempfile
from collections.abc import Sequence
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from flask import Flask
from flask.testing import FlaskClient
from tests.conftest import PASSWORD, USERNAME
from tests.restore import files, filled
from tests.routes.conftest import Portfolio, sent
from werkzeug.test import TestResponse

from domain import refresh
from export import service as export_service
from feed.fake import FakeFeed
from main import create_app
from restore import reader, service
from routes import restore_routes
from setup import clock
from setup.config import Config
from setup.db import DB_FILENAME, connect

TICK = "Delete everything in the app and restore this export"
DONE = "Export restored. Every row was compared with the file and matches."


def words(html: str) -> str:
    """The page's text, without tags and with spaces run together."""
    return " ".join(re.sub(r"<[^>]+>", " ", html).split())


@pytest.fixture(scope="module")
def export(tmp_path_factory: pytest.TempPathFactory) -> bytes:
    path = tmp_path_factory.mktemp("restore") / "portfolio.db"
    filled.make(path)
    return files.export_of(path)


def upload(
    client: FlaskClient, data: bytes, name: str = "export.zip", **fields: str
) -> TestResponse:
    # What a page opened now would say the form was made for.
    page = client.get("/export/restore").text
    found = re.search(r'name="generation" value="([^"]*)"', page)
    made_for = {"generation": found[1]} if found else {}
    form: dict[str, Any] = {"step": "check", **sent(), **made_for, **fields}
    form["export"] = (io.BytesIO(data), name)
    return client.post("/export/restore", data=form, content_type="multipart/form-data")


def confirm(
    client: FlaskClient, data: bytes, checked: bytes | None = None, **fields: str
) -> TestResponse:
    """As the page that a check of ``checked`` gives would send it."""
    digest = hashlib.sha256(data if checked is None else checked).hexdigest()
    once = fields.pop("submission_id", "") or sent()["submission_id"]
    with client.session_transaction() as session:
        login = session.get("session_id", "")
    issued = int(clock.utc_now().timestamp())
    token = restore_routes.checked_token("test-secret-key", once, digest, login, issued)
    fields = {"replace": "yes", "checked": token, **fields}
    return upload(client, data, step="confirm", submission_id=once, **fields)


def database(app: Flask) -> Path:
    path: Path = app.extensions["portfolio_config"].data_dir / DB_FILENAME
    return path


def names(path: Path) -> list[str]:
    with closing(sqlite3.connect(path)) as conn:
        rows = conn.execute("SELECT name FROM instruments ORDER BY name")
        return [row[0] for row in rows]


def backups(app: Flask) -> list[Path]:
    folder = app.extensions["portfolio_config"].data_dir / "backups"
    return sorted(folder.glob("*")) if folder.is_dir() else []


OWN = ["Cobalt Cloud", "Orchid Bank"]


def unchanged(app: Flask) -> bool:
    return names(database(app)) == OWN


# --- the pages ---------------------------------------------------------------


def test_the_export_page_leads_here(auth_client: FlaskClient) -> None:
    html = auth_client.get("/export").text
    assert re.search(r'href="/export/restore"[^>]*>\s*Restore from an export', html)
    text = words(html)
    assert "The CSV download can also be read back" in text
    assert "The workbook cannot, because a spreadsheet rounds long figures." in text
    assert "cannot read it back" not in text


def test_the_page_says_what_restoring_does(auth_client: FlaskClient) -> None:
    html = auth_client.get("/export/restore").text
    text = words(html)
    assert (
        "Choose an export downloaded as CSV files (.zip). Restoring deletes "
        "everything in the app and puts back what the export holds." in text
    )
    assert "Nothing changes until you confirm." in text
    assert "Only the file restore.json inside the .zip is read" in text
    assert "The log of price refreshes and the last undo are not in an export." in text
    assert "made before restoring was added cannot be restored" in text
    assert re.search(r'<input[^>]+type="file"[^>]+name="export"', html)
    assert 'accept=".zip"' in html
    assert "Check this file" in text
    assert TICK not in text


def test_checking_shows_both_sides_and_writes_nothing(
    app: Flask, auth_client: FlaskClient, two_markets: Portfolio, export: bytes
) -> None:
    response = upload(auth_client, export)
    assert response.status_code == 200
    html = response.text
    text = words(html)
    assert "What would be restored" in text
    assert "Exported on 2 Jan 2027 at 09:30." in text
    assert "In the file" in text
    assert "In the app now" in text
    rows = {
        words(label): (words(new), words(now))
        for label, new, now in re.findall(
            r'<th scope="row">(.*?)</th>\s*<td[^>]*>(.*?)</td>\s*<td[^>]*>(.*?)</td>',
            html,
            re.DOTALL,
        )
    }
    assert rows["Instruments"] == ("3", "2")
    assert rows["Transactions"] == ("5", "3")
    assert rows["History rows"] == ("2", "0")
    assert rows["Exchange rates"] == ("2", "1")
    assert rows["Spreadsheet imports"] == ("2", "0")
    assert "Restore 5 transactions and 2 history rows" in text
    assert "A backup is taken first, in the backups folder" in text
    assert "before-restore-" in text
    assert "login name and password" in text
    assert re.search(r'<input[^>]+name="replace"[^>]+required', html)
    assert TICK in text
    assert unchanged(app)
    assert backups(app) == []


def test_confirming_backs_up_then_replaces(
    app: Flask, auth_client: FlaskClient, two_markets: Portfolio, export: bytes
) -> None:
    response = confirm(auth_client, export)
    assert response.status_code == 302, words(response.text)
    assert response.headers["Location"] == "/"
    text = words(auth_client.get("/").text)
    assert DONE in text
    [backup] = backups(app)
    assert re.fullmatch(r"before-restore-\d{8}-\d{6}\.sqlite3", backup.name)
    assert f"backups/{backup.name} in the data folder" in text
    assert stat.S_IMODE(backup.stat().st_mode) == 0o600
    assert names(backup) == OWN
    assert names(database(app))[0] == "=Orchid Bank 投資"
    # Still logged in: the login is not in an export.
    assert auth_client.get("/export").status_code == 200


def test_the_confirm_page_is_what_confirms(
    app: Flask, auth_client: FlaskClient, two_markets: Portfolio, export: bytes
) -> None:
    page = upload(auth_client, export).text

    def field(name: str) -> str:
        found = re.search(rf'name="{name}" value="([^"]+)"', page)
        assert found, name
        return found[1]

    response = upload(
        auth_client,
        export,
        step="confirm",
        replace="yes",
        submission_id=field("submission_id"),
        checked=field("checked"),
    )
    assert response.status_code == 302, words(response.text)


@pytest.mark.parametrize("made_up", ["", "é", hashlib.sha256(b"x").hexdigest()])
def test_a_confirm_without_the_check_is_refused(
    app: Flask,
    auth_client: FlaskClient,
    two_markets: Portfolio,
    export: bytes,
    made_up: str,
) -> None:
    # The file's own digest is not enough: only the app can sign it.
    digest = hashlib.sha256(export).hexdigest()
    response = upload(
        auth_client,
        export,
        step="confirm",
        replace="yes",
        digest=digest,
        checked=made_up or digest,
    )
    assert "That is not the file you checked" in words(response.text)
    assert unchanged(app)
    assert backups(app) == []


def test_an_upgraded_export_says_what_was_compared(
    auth_client: FlaskClient,
) -> None:
    data = (
        Path(__file__).parents[1] / "restore" / "version1-restore.json"
    ).read_bytes()
    assert confirm(auth_client, files.holding(data)).status_code == 302
    text = words(auth_client.get("/").text)
    assert DONE not in text
    assert (
        "Export restored. The file was made by an earlier version of the app, so "
        "its rows were brought up to date first; every row was then compared and "
        "matches." in text
    )


def test_an_empty_app_is_backed_up_too(
    app: Flask, auth_client: FlaskClient, export: bytes
) -> None:
    assert confirm(auth_client, export).status_code == 302
    assert len(backups(app)) == 1


def test_the_same_form_sent_twice_restores_once(
    app: Flask, auth_client: FlaskClient, two_markets: Portfolio, export: bytes
) -> None:
    once = sent()["submission_id"]
    confirm(auth_client, export, submission_id=once)
    response = confirm(auth_client, export, submission_id=once)
    assert response.status_code == 302
    assert "already saved" in words(auth_client.get("/").text)
    assert len(backups(app)) == 1


# --- what is refused ---------------------------------------------------------


def test_the_box_must_be_ticked(
    app: Flask, auth_client: FlaskClient, two_markets: Portfolio, export: bytes
) -> None:
    response = confirm(auth_client, export, replace="")
    assert "Nothing was restored. Check the file again, then tick the box" in words(
        response.text
    )
    assert unchanged(app)
    assert backups(app) == []


def test_another_file_at_the_confirm_step(
    app: Flask, auth_client: FlaskClient, two_markets: Portfolio, export: bytes
) -> None:
    response = confirm(auth_client, export, checked=b"another")
    assert "That is not the file you checked, so nothing was restored." in words(
        response.text
    )
    assert unchanged(app)


def test_no_file_chosen(auth_client: FlaskClient) -> None:
    response = auth_client.post(
        "/export/restore",
        data={"step": "check", **sent()},
        content_type="multipart/form-data",
    )
    assert "Choose the .zip file first." in words(response.text)


def test_a_form_without_its_id(auth_client: FlaskClient, export: bytes) -> None:
    response = upload(auth_client, export, submission_id="x")
    assert response.status_code == 400


def _old_zip(export: bytes) -> bytes:
    old = files.members(export)
    del old["restore.json"]
    return files.zipped(old)


@pytest.mark.parametrize("step", [upload, confirm])
def test_a_refused_file_says_why_and_changes_nothing(
    app: Flask,
    auth_client: FlaskClient,
    two_markets: Portfolio,
    export: bytes,
    step: Any,
) -> None:
    def oversold(found: files.Document) -> None:
        files.cell(found, "transactions", 5, "units", "1")

    for data, said in (
        (b"not a zip", reader.NOT_EXPORT),
        (_old_zip(export), reader.TOO_OLD),
        (files.changed(export, oversold), "transactions, row 5 (Cannot sell"),
    ):
        response = step(auth_client, data)
        assert response.status_code == 200
        assert said.replace('"', "&#34;") in response.text
        assert "Check this file" in response.text
    assert unchanged(app)
    assert backups(app) == []


@pytest.mark.parametrize("size", [11, 30])
def test_a_file_too_large_gets_the_sentence_page(
    app: Flask, auth_client: FlaskClient, size: int
) -> None:
    response = upload(auth_client, b"x" * (size * 1024 * 1024))
    assert response.status_code == 413
    assert "The file is larger than 10 MB." in words(response.text)
    assert "Restore from an export" in response.text


def test_the_upload_is_never_written_to_disk(
    auth_client: FlaskClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(*_args: object, **_kwargs: object) -> None:
        pytest.fail("the upload went to a temporary file")

    monkeypatch.setattr(tempfile.SpooledTemporaryFile, "rollover", refuse)
    monkeypatch.setattr(tempfile, "TemporaryFile", refuse)
    response = upload(auth_client, b"x" * (2 * 1024 * 1024))
    assert "This is not an export of this app." in words(response.text)


def test_an_unforeseen_failure_logs_no_content(
    auth_client: FlaskClient,
    export: bytes,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    def explode(*_args: object) -> None:
        raise ArithmeticError("Orchid Bank 603")

    monkeypatch.setattr(service, "prepare", explode)
    with caplog.at_level(logging.DEBUG):
        response = upload(auth_client, export)
    assert response.status_code == 200
    assert reader.DAMAGED in response.text
    assert "ArithmeticError" in caplog.text
    assert "Orchid" not in caplog.text


# --- when it cannot be done --------------------------------------------------


def test_no_backup_means_nothing_is_deleted(
    app: Flask,
    auth_client: FlaskClient,
    two_markets: Portfolio,
    export: bytes,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def full(*_args: object) -> None:
        raise OSError("No space left on device")

    monkeypatch.setattr("routes.restore_routes.write_backup_before", full)
    response = confirm(auth_client, export)
    assert "The backup could not be written, so nothing was changed." in words(
        response.text
    )
    assert unchanged(app)


def test_a_failure_half_way_keeps_what_was_there(
    app: Flask,
    auth_client: FlaskClient,
    two_markets: Portfolio,
    export: bytes,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    def whole() -> list[str]:
        with closing(connect(database(app))) as conn:
            return list(conn.iterdump())

    before = whole()
    insert = service._insert

    def fail(
        conn: sqlite3.Connection, table: str, columns: Sequence[str], row: Any
    ) -> None:
        # Only in the app's own database, not in the scratch one.
        if table == "prices" and conn.execute("PRAGMA database_list").fetchone()[2]:
            raise sqlite3.OperationalError("disk is full near Orchid Bank")
        insert(conn, table, columns, row)

    monkeypatch.setattr(service, "_insert", fail)
    response = confirm(auth_client, export)
    assert "The restore failed and nothing was changed." in words(response.text)
    assert whole() == before
    assert "OperationalError" in caplog.text
    assert "Orchid" not in caplog.text


def test_not_while_prices_are_being_refreshed(
    app: Flask, auth_client: FlaskClient, two_markets: Portfolio, export: bytes
) -> None:
    with refresh.paused():
        response = confirm(auth_client, export)
    assert "Prices are being refreshed. Wait a minute, then try again." in words(
        response.text
    )
    assert unchanged(app)
    assert backups(app) == []


def test_no_refresh_starts_while_the_rows_are_replaced(
    auth_client: FlaskClient, export: bytes, monkeypatch: pytest.MonkeyPatch
) -> None:
    running: list[bool] = []
    real = service.restore

    def noted(*args: Any, **kwargs: Any) -> dict[str, int]:
        running.append(refresh.is_running())
        return real(*args, **kwargs)

    monkeypatch.setattr(service, "restore", noted)
    assert confirm(auth_client, export).status_code == 302
    assert running == [True]
    assert not refresh.is_running()


@pytest.mark.parametrize("step", [upload, confirm])
def test_one_export_or_restore_at_a_time(
    app: Flask,
    auth_client: FlaskClient,
    two_markets: Portfolio,
    export: bytes,
    monkeypatch: pytest.MonkeyPatch,
    step: Any,
) -> None:
    monkeypatch.setattr(export_service, "WAIT_SECONDS", 0.05)
    with export_service.exclusive():
        response = step(auth_client, export)
    assert response.status_code == 503
    assert response.headers["Retry-After"] == "5"
    assert "Another export or restore is still running." in words(response.text)
    assert unchanged(app)
    assert step(auth_client, export).status_code in (200, 302)


# --- who may -----------------------------------------------------------------


def test_the_pages_need_a_login(app: Flask, client: FlaskClient, export: bytes) -> None:
    for response in (
        client.get("/export/restore"),
        confirm(client, export),
        confirm(client, b"x" * (11 * 1024 * 1024)),
    ):
        assert response.status_code == 302
        assert "/login" in response.headers["Location"]
    assert names(database(app)) == []


def test_sending_a_file_needs_the_csrf_token(csrf_app: Flask, export: bytes) -> None:
    client = csrf_app.test_client()
    page = client.get("/login").text
    token = re.search(r'name="csrf_token" value="([^"]+)"', page)
    assert token
    client.post(
        "/login",
        data={"username": USERNAME, "password": PASSWORD, "csrf_token": token[1]},
    )
    assert client.get("/export/restore").status_code == 200
    assert confirm(client, export).status_code == 400
    assert names(database(csrf_app)) == []


def test_other_computers_are_refused(auth_client: FlaskClient) -> None:
    far = {"REMOTE_ADDR": "192.0.2.7"}
    assert auth_client.get("/export/restore", environ_base=far).status_code == 403
    assert auth_client.post("/export/restore", environ_base=far).status_code == 403


def test_the_demo_cannot_be_restored_over(config: Config, export: bytes) -> None:
    app = create_app(replace(config, demo=True), feed=FakeFeed({}))
    app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)
    client = app.test_client()
    client.post("/login", data={"username": USERNAME, "password": PASSWORD})
    before = names(database(app))
    page = client.get("/export/restore")
    assert page.status_code == 200
    assert "Restoring is switched off in demo mode" in words(page.text)
    assert 'type="file"' not in page.text
    response = confirm(client, export)
    assert response.status_code == 403
    assert "Restoring is switched off in demo mode" in words(response.text)
    assert names(database(app)) == before
    assert backups(app) == []
