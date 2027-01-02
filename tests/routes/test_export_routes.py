"""The export page and the two downloads."""

import io
import zipfile

import pytest
from flask import Flask
from flask.testing import FlaskClient
from openpyxl import load_workbook
from tests.conftest import today
from tests.routes.conftest import Portfolio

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
    response = auth_client.get(path, environ_base={"REMOTE_ADDR": "192.0.2.7"})
    assert response.status_code == 403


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
    response = auth_client.get(path)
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
    book = load_workbook(io.BytesIO(auth_client.get("/export/portfolio.xlsx").data))
    names = [row[1] for row in book["Instruments"].iter_rows(values_only=True)]
    assert names == ["Name", "Orchid Bank", "Cobalt Cloud"]
    data = auth_client.get("/export/portfolio.zip").data
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        assert b"Cobalt Cloud" in archive.read("instruments.csv")


def test_no_password_hash_or_key_is_in_a_file(
    app: Flask, auth_client: FlaskClient, two_markets: Portfolio
) -> None:
    config = app.extensions["portfolio_config"]
    data = auth_client.get("/export/portfolio.zip").data
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        everything = b"".join(archive.read(name) for name in archive.namelist())
    assert config.admin_password_hash.encode() not in everything
    assert config.secret_key.encode() not in everything


@pytest.mark.parametrize("site", ["cross-site", "same-site"])
def test_a_download_another_site_asks_for_goes_to_the_page(
    auth_client: FlaskClient, site: str
) -> None:
    for path in PATHS[1:]:
        response = auth_client.get(path, headers={"Sec-Fetch-Site": site})
        assert response.status_code == 302
        assert response.headers["Location"] == "/export"


@pytest.mark.parametrize("site", ["same-origin", "none"])
def test_a_download_the_owner_asks_for_is_given(
    auth_client: FlaskClient, site: str
) -> None:
    for path in PATHS[1:]:
        response = auth_client.get(path, headers={"Sec-Fetch-Site": site})
        assert response.status_code == 200


def test_the_page_says_what_an_export_holds(
    auth_client: FlaskClient, two_markets: Portfolio
) -> None:
    page = auth_client.get("/export").get_data(as_text=True)
    assert "2 instruments, 3 transactions, 0 cash entries" in page
    assert "0 days of history" in page
    assert "real figures" in page
    assert "cannot read it back" in page
    assert "docs/deployment.md" in page
    assert 'href="/export/portfolio.xlsx"' in page
    assert 'href="/export/portfolio.zip"' in page


def test_the_page_of_an_empty_app(auth_client: FlaskClient) -> None:
    page = auth_client.get("/export").get_data(as_text=True)
    assert "Nothing is recorded yet" in page


def test_more_leads_to_the_page(auth_client: FlaskClient) -> None:
    page = auth_client.get("/export").get_data(as_text=True)
    assert 'href="/export"' in page
    assert "Import from spreadsheet" in page
