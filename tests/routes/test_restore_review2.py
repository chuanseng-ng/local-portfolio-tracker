"""A restore keeps History's caveat, a check runs out, and a form opened before
the portfolio was replaced saves nothing. All figures invented."""

import datetime as dt
import hashlib
import io
import json
import re
import sqlite3
from collections.abc import Callable
from contextlib import closing
from pathlib import Path

import pytest
from flask import Flask
from flask.testing import FlaskClient
from tests.importer import workbook
from tests.restore import files
from tests.routes.conftest import Portfolio, sent
from tests.routes.test_restore_routes import (
    confirm,
    database,
    upload,
    words,
)

from repository import imports
from routes import restore_routes
from setup import clock
from setup.db import connect, migrate

STALE = (
    "The portfolio or its markets changed since this page was opened. Nothing "
    "was saved; open the page again."
)
CAVEAT = "except perhaps that of 31 Dec 2026, the day of the import"
GENERATION = re.compile(r'name="generation" value="([^"]*)"')


def applied(conn: sqlite3.Connection, number: str, utc: str) -> None:
    conn.execute(
        "UPDATE schema_migrations SET applied_at = ? WHERE name LIKE ?",
        (utc, f"{number}_%"),
    )


def upgraded_after_the_import(conn: sqlite3.Connection) -> None:
    """Created long before other holdings came, and upgraded on 2 Jan."""
    applied(conn, "0001", "2026-12-01 00:00:00")
    applied(conn, "0008", "2027-01-01 15:00:00")


def with_history(conn: sqlite3.Connection) -> None:
    for day in ("2026-12-30", "2026-12-31", "2027-01-01"):
        conn.execute(
            "INSERT INTO snapshots (date, cost, value, cash, unrealised, realised, "
            "dividends_collected, expected_annual_dividends, scope) "
            "VALUES (?, '1', '2', '0', '1', '0', '0', '0', 'all')",
            (day,),
        )
    imports.create_run(
        conn, dt.datetime(2026, 12, 31, 12, tzinfo=dt.UTC), "a.xlsx", {}, [], []
    )


def source(
    path: Path, times: Callable[[sqlite3.Connection], None] | None = None
) -> bytes:
    """The export of a database with that history."""
    with closing(connect(path)) as conn:
        migrate(conn)
        if times:
            times(conn)
        with_history(conn)
        conn.commit()
        return files.export(conn)


def history(client: FlaskClient) -> str:
    return words(client.get("/history?range=all").text)


# --- History's caveat ---------------------------------------------------------


def test_the_caveat_goes_with_the_export_to_a_new_app(
    auth_client: FlaskClient, tmp_path: Path
) -> None:
    export = source(tmp_path / "source.db", upgraded_after_the_import)
    assert files.document(export)["unsure_day"] == "2026-12-31"
    assert confirm(auth_client, export).status_code == 302
    assert CAVEAT in history(auth_client)


def test_no_caveat_appears_in_an_old_app(
    auth_client: FlaskClient, portfolio: Portfolio, tmp_path: Path
) -> None:
    export = source(tmp_path / "source.db")
    assert files.document(export)["unsure_day"] is None
    upgraded_after_the_import(portfolio.conn)
    portfolio.conn.commit()
    assert confirm(auth_client, export).status_code == 302
    assert "except perhaps" not in history(auth_client)


def test_an_export_of_a_restored_app_says_the_same(
    app: Flask, auth_client: FlaskClient, tmp_path: Path
) -> None:
    export = source(tmp_path / "source.db", upgraded_after_the_import)
    confirm(auth_client, export)
    again = files.export_of(database(app))
    assert files.document(again)["unsure_day"] == "2026-12-31"


@pytest.mark.parametrize("upgraded", [True, False])
def test_a_file_that_does_not_say_admits_the_doubt(
    auth_client: FlaskClient, tmp_path: Path, upgraded: bool
) -> None:
    times = upgraded_after_the_import if upgraded else None
    export = source(tmp_path / "source.db", times)
    older = files.changed(export, lambda found: found.pop("unsure_day"))
    assert confirm(auth_client, older).status_code == 302
    # The file cannot tell the two apart, so neither can the app.
    assert CAVEAT in history(auth_client)


@pytest.mark.parametrize("value", ["yesterday", 5, "2026-13-01", "", ["2026-12-31"]])
def test_a_day_that_cannot_be_is_refused(
    auth_client: FlaskClient, tmp_path: Path, value: object
) -> None:
    export = source(tmp_path / "source.db")
    bad = files.changed(export, lambda found: found.update(unsure_day=value))
    assert "The export is damaged" in words(upload(auth_client, bad).text)


def test_a_later_import_goes_by_this_apps_own_times(
    auth_client: FlaskClient, portfolio: Portfolio, tmp_path: Path
) -> None:
    export = source(tmp_path / "source.db", upgraded_after_the_import)
    confirm(auth_client, export)
    imports.delete_all(portfolio.conn)
    with_history(portfolio.conn)
    portfolio.conn.commit()
    assert "except perhaps" not in history(auth_client)


# --- the check runs out -------------------------------------------------------


def later(monkeypatch: pytest.MonkeyPatch, **by: float) -> None:
    then = clock.utc_now() + dt.timedelta(**by)
    monkeypatch.setattr(clock, "utc_now", lambda: then)


def checked(client: FlaskClient, data: bytes) -> dict[str, str]:
    """The hidden fields of the confirm form that a check gives."""
    html = upload(client, data).text
    form = html.split('name="step" value="confirm"')[0].rsplit("<form", 1)[1]
    end = html.split('name="step" value="confirm"')[1].split("</form>")[0]
    found = dict(re.findall(r'name="(\w+)" value="([^"]*)"', form + end))
    found.pop("csrf_token")
    found.pop("replace")
    return found


def send_confirm(client: FlaskClient, data: bytes, fields: dict[str, str]) -> str:
    form = {**fields, "step": "confirm", "replace": "yes"}
    response = client.post(
        "/export/restore",
        data={**form, "export": (io.BytesIO(data), "e.zip")},
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    return words(response.text)


@pytest.mark.parametrize(("minutes", "restored"), [(59, True), (61, False)])
def test_a_check_is_good_for_an_hour(
    auth_client: FlaskClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    minutes: int,
    restored: bool,
) -> None:
    export = source(tmp_path / "source.db")
    fields = checked(auth_client, export)
    later(monkeypatch, minutes=minutes)
    said = send_confirm(auth_client, export, fields)
    assert ("Export restored" in said) is restored
    assert (restore_routes.OLD_CHECK in said) is not restored


def test_the_time_of_a_check_cannot_be_changed(
    auth_client: FlaskClient, tmp_path: Path
) -> None:
    export = source(tmp_path / "source.db")
    fields = checked(auth_client, export)
    issued, _, mark = fields["checked"].partition(".")
    fields["checked"] = f"{int(issued) + 60}.{mark}"
    assert restore_routes.ANOTHER_FILE in send_confirm(auth_client, export, fields)


@pytest.mark.parametrize("stamp", ["123456789012x", "9" * 5000, "", "١٢٣"])
def test_a_time_that_is_no_number_is_refused_not_an_error(
    auth_client: FlaskClient, tmp_path: Path, stamp: str
) -> None:
    export = source(tmp_path / "source.db")
    fields = checked(auth_client, export)
    mark = fields["checked"].partition(".")[2]
    fields["checked"] = f"{stamp}.{mark}"
    assert restore_routes.ANOTHER_FILE in send_confirm(auth_client, export, fields)


def test_a_check_belongs_to_the_session_that_made_it(
    app: Flask, auth_client: FlaskClient, tmp_path: Path
) -> None:
    export = source(tmp_path / "source.db")
    fields = checked(auth_client, export)
    auth_client.post("/logout")
    auth_client.post(
        "/login", data={"username": "tester", "password": "not-a-real-password"}
    )
    assert restore_routes.ANOTHER_FILE in send_confirm(auth_client, export, fields)


# --- forms opened before the portfolio was replaced ---------------------------


def generation(client: FlaskClient, path: str) -> str:
    found = GENERATION.findall(client.get(path).text)
    assert found
    return str(found[0])


def names(conn: sqlite3.Connection) -> list[tuple[str, str | None]]:
    rows = conn.execute("SELECT name, manual_price FROM instruments ORDER BY id")
    return [tuple(row) for row in rows]


def restore_over(client: FlaskClient, app: Flask) -> None:
    export = files.export_of(database(app))
    assert confirm(client, export, generation=generation(client, "/")).status_code == (
        302
    )


def import_over(client: FlaskClient, app: Flask) -> None:
    data = workbook.build()
    form = {
        "step": "confirm",
        "wipe": "yes",
        "generation": generation(client, "/import"),
        "digest": hashlib.sha256(data).hexdigest(),
        "leave_out_crypto": "yes",
        "checked_leave_out_crypto": "yes",
        **sent(),
    }
    response = client.post(
        "/import",
        data={**form, "workbook": (io.BytesIO(data), "invented.xlsx")},
        content_type="multipart/form-data",
    )
    assert response.status_code == 302


@pytest.mark.parametrize("replace", [restore_over, import_over])
def test_a_form_from_before_saves_nothing(
    app: Flask,
    auth_client: FlaskClient,
    two_markets: Portfolio,
    replace: Callable[[FlaskClient, Flask], None],
) -> None:
    conn = two_markets.conn
    item = conn.execute("SELECT min(id) FROM instruments").fetchone()[0]
    old = generation(auth_client, f"/instruments/{item}")
    replace(auth_client, app)
    before = names(conn)
    edit = {
        "name": "Stale Name",
        "category": "Growth",
        "manual_price": "99",
        "generation": old,
        **sent(),
    }
    add = {"name": "Stale New", "market": "SGD", "category": "Growth"}
    for path, form in (
        (f"/instruments/{item}", edit),
        ("/instruments/new", {**add, "generation": old, **sent()}),
        # A page from before this field was added has none.
        ("/instruments/new", {**add, **sent()}),
    ):
        response = auth_client.post(path, data=form)
        assert response.status_code == 409
        assert STALE in words(response.text)
    assert names(conn) == before

    fresh = generation(auth_client, "/instruments/new")
    assert fresh != old
    response = auth_client.post(
        "/instruments/new", data={**add, "generation": fresh, **sent()}
    )
    assert response.status_code == 302
    assert ("Stale New", None) in names(conn)


def test_a_replacement_while_a_form_waits_for_the_database_is_seen(
    app: Flask, auth_client: FlaskClient, two_markets: Portfolio
) -> None:
    """The first look is passed, and another request replaces everything before
    this one holds the write lock."""
    conn = two_markets.conn
    before = names(conn)

    def replace_everything() -> None:
        with closing(connect(database(app))) as other:
            imports.delete_all(other)
            other.commit()

    # Runs after the app's own hooks, so after its first look.
    app.before_request_funcs[None].append(replace_everything)
    add = {"name": "Late", "market": "SGD", "category": "Growth", **sent()}
    response = auth_client.post("/instruments/new", data=add)
    assert response.status_code == 409
    assert names(conn) == [] != before


def test_every_form_that_saves_says_which_portfolio_it_was_made_for() -> None:
    folder = Path(__file__).parents[2] / "src" / "templates"
    # Logging in and out, and the two downloads, save nothing of the portfolio.
    exempt = {"auth.logout", "export.workbook", "export.csv_files"}
    for path in folder.glob("*.html"):
        if path.name == "login.html":
            continue
        page = path.read_text("utf-8")
        for form in re.findall(r"<form[^>]*method=\"post\".*?</form>", page, re.S):
            if not any(f"'{name}'" in form for name in exempt):
                assert "{{ generation_field() }}" in form, (path.name, form[:80])


def test_the_page_for_too_large_a_file_says_which_portfolio_too(
    auth_client: FlaskClient, tmp_path: Path
) -> None:
    confirm(auth_client, source(tmp_path / "source.db"))
    wanted = generation(auth_client, "/export/restore")
    response = auth_client.post(
        "/export/restore",
        data={"export": (io.BytesIO(bytes(12 * 1024 * 1024)), "e.zip")},
        content_type="multipart/form-data",
    )
    assert "larger than 10 MB" in response.text
    assert GENERATION.findall(response.text) == [wanted]


def test_the_saved_notes_are_not_in_an_export(
    app: Flask, auth_client: FlaskClient, tmp_path: Path
) -> None:
    confirm(auth_client, source(tmp_path / "source.db"))
    document = files.document(files.export_of(database(app)))
    assert "settings" not in document["tables"]
    assert "generation" not in json.dumps(document)
