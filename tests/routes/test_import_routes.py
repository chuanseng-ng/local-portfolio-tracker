"""The import page and the report, driven with workbooks built here."""

import hashlib
import io
import logging
import re
import sqlite3
import stat
import tempfile
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from flask import Flask
from flask.testing import FlaskClient
from tests.importer import workbook
from tests.routes.conftest import Portfolio, sent
from werkzeug.test import TestResponse

from importer import service
from setup.db import DB_FILENAME, connect

HAPPY_MATCH = (
    "Everything matches the spreadsheet: 5 instruments and 10 transaction rows "
    "compared."
)
TICK = "Delete everything in the app and import again"


def words(html: str) -> str:
    """The page's text, without tags and with spaces run together."""
    return " ".join(re.sub(r"<[^>]+>", "", html).split())


def upload(
    client: FlaskClient,
    data: bytes,
    name: str = "portfolio.xlsx",
    **fields: str,
) -> TestResponse:
    form: dict[str, Any] = {"step": "check", **sent(), **fields}
    form["workbook"] = (io.BytesIO(data), name)
    return client.post("/import", data=form, content_type="multipart/form-data")


def confirm(
    client: FlaskClient, data: bytes, checked: bytes | None = None, **fields: str
) -> TestResponse:
    digest = hashlib.sha256(data if checked is None else checked).hexdigest()
    return upload(client, data, step="confirm", digest=digest, **fields)


def count(app: Flask, table: str) -> int:
    path = app.extensions["portfolio_config"].data_dir / DB_FILENAME
    with closing(connect(path)) as conn:
        return int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])  # noqa: S608


def backups(app: Flask) -> list[Path]:
    folder = app.extensions["portfolio_config"].data_dir / "backups"
    return sorted(folder.glob("*")) if folder.is_dir() else []


def flashed(client: FlaskClient, response: TestResponse) -> str:
    return words(client.get(response.headers["Location"]).text)


def imported(client: FlaskClient, sheets: workbook.Sheets | None = None) -> str:
    """Import a workbook and return the report page."""
    response = confirm(client, workbook.build(sheets))
    assert response.status_code == 302, words(response.text)
    return client.get("/import/report").text


# --- the page ----------------------------------------------------------------


def test_the_page_explains_the_three_steps(auth_client: FlaskClient) -> None:
    html = auth_client.get("/import").text
    text = words(html)
    assert "Download your spreadsheet from Google Sheets as an .xlsx file." in text
    assert "Choose that file here and check it." in text
    assert "read the report" in text
    assert re.search(r'<input[^>]+type="file"[^>]+name="workbook"', html)
    assert 'accept=".xlsx"' in html
    assert "Check this file" in text
    assert 'enctype="multipart/form-data"' in html
    assert TICK not in text


def test_a_page_with_data_says_so_but_checks_without_the_box(
    auth_client: FlaskClient, two_markets: Portfolio
) -> None:
    html = auth_client.get("/import").text
    text = words(html)
    assert "The app already holds data." in text
    assert "Checking a file changes nothing." in text
    # The box belongs to the step that deletes, not to the one that looks.
    assert TICK not in text
    assert 'name="wipe"' not in html


def test_the_menu_leads_to_the_page(auth_client: FlaskClient) -> None:
    html = auth_client.get("/").text
    assert re.search(r'href="/import"[^>]*>\s*Import from spreadsheet', html)


def test_the_empty_summary_offers_the_import(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    html = auth_client.get("/").text
    assert re.search(
        r'href="/import">\s*Coming from the spreadsheet\? Import it\.\s*</a>', html
    )
    # An instrument with nothing recorded shows no holdings, but is data.
    portfolio.instrument("Orchid Bank")
    assert "Coming from the spreadsheet?" not in auth_client.get("/").text


# --- who may, and how often --------------------------------------------------


@pytest.mark.parametrize("path", ["/import", "/import/report"])
def test_the_pages_need_a_login(client: FlaskClient, path: str) -> None:
    response = client.get(path)
    assert response.status_code == 302
    assert "/login" in response.headers["Location"]


def test_sending_a_file_needs_a_login(app: Flask, client: FlaskClient) -> None:
    for data in (workbook.build(), b"x" * (11 * 1024 * 1024)):
        response = confirm(client, data)
        assert response.status_code == 302
        assert "/login" in response.headers["Location"]
    assert count(app, "instruments") == 0


def test_sending_a_file_needs_the_csrf_token(csrf_app: Flask) -> None:
    client = csrf_app.test_client()
    html = client.get("/login").text
    token = re.search(r'name="csrf_token" value="([^"]+)"', html)
    assert token
    client.post(
        "/login",
        data={
            "username": "tester",
            "password": "not-a-real-password",
            "csrf_token": token[1],
        },
    )
    response = confirm(client, workbook.build())
    assert response.status_code == 400
    assert count(csrf_app, "instruments") == 0


@pytest.mark.parametrize("step", ["check", "confirm"])
def test_a_form_without_its_id_is_refused(
    app: Flask, auth_client: FlaskClient, step: str
) -> None:
    response = upload(auth_client, workbook.build(), step=step, submission_id="")
    assert response.status_code == 400
    assert "This form could not be submitted." in response.text
    assert count(app, "instruments") == 0


def test_the_confirm_form_sent_twice_imports_once(
    app: Flask, auth_client: FlaskClient
) -> None:
    data = workbook.build()
    form_id = sent()["submission_id"]
    first = confirm(auth_client, data, submission_id=form_id)
    flashed(auth_client, first)
    again = confirm(auth_client, data, submission_id=form_id)
    assert again.status_code == 302
    assert again.headers["Location"] == first.headers["Location"]
    assert "That form was already saved" in flashed(auth_client, again)
    assert count(app, "transactions") == 10
    assert count(app, "import_runs") == 1


def test_a_second_import_from_another_tab_is_refused(
    app: Flask, auth_client: FlaskClient
) -> None:
    data = workbook.build()
    confirm(auth_client, data)
    response = confirm(auth_client, data)
    assert response.status_code == 200
    assert "nothing was imported" in words(response.text).lower()
    assert count(app, "transactions") == 10
    assert backups(app) == []


# --- step 1: checking --------------------------------------------------------


def test_checking_says_what_would_be_imported_and_writes_nothing(
    app: Flask, auth_client: FlaskClient
) -> None:
    data = workbook.build()
    response = upload(auth_client, data, name="My <portfolio>.xlsx")
    assert response.status_code == 200
    text = words(response.text)
    assert "Import 10 transactions and 2 history rows" in text
    assert "My &lt;portfolio&gt;.xlsx" in response.text
    assert hashlib.sha256(data).hexdigest()[:12] in text
    assert f'value="{hashlib.sha256(data).hexdigest()}"' in response.text
    for line in (
        "Instruments 6",
        "Transactions 10",
        "Cash entries 2",
        "History rows 2",
        "Unlisted holdings 2",
        "CPF and SRS balances 3",
        "Exchange rates 2",
    ):
        assert line in text, line
    assert "Transactions run from 2 Jan 2024 to 3 Jun 2024." in text
    assert "History runs from 31 May 2024 to 30 Jun 2024." in text
    assert re.search(r"\d+ blank template rows? will be skipped\.", text)
    assert TICK not in text
    for table in ("instruments", "transactions", "import_runs", "snapshots"):
        assert count(app, table) == 0, table


def test_problems_are_listed_by_sheet_and_row(
    app: Flask, auth_client: FlaskClient
) -> None:
    sheets = workbook.happy()
    sheets["Transactions"][1][1] = "<b>Gift</b>"
    sheets["Cash Register"][1][1] = "Sideways"
    response = upload(auth_client, workbook.build(sheets))
    assert response.status_code == 200
    text = words(response.text)
    assert "Transactions Row 2: Type is" in text
    assert "Cash Register Row 2: Money Flow is" in text
    assert "<b>Gift" not in response.text
    assert "Nothing was imported." in text
    assert count(app, "instruments") == 0


def test_the_form_to_try_again_comes_before_the_problems(
    auth_client: FlaskClient,
) -> None:
    sheets = workbook.happy()
    sheets["Transactions"][1][1] = "Gift"
    html = upload(auth_client, workbook.build(sheets)).text
    assert html.index("Nothing was imported.") < html.index('name="workbook"')
    assert html.index('name="workbook"') < html.index("Row 2:")


def test_at_most_200_problems_are_listed(auth_client: FlaskClient) -> None:
    sheets = workbook.happy()
    sheets["Transactions"][1:1] = [
        workbook.txn(workbook.day(2024, 1, 2), "Gift", "Orchid Bank", 1, 1)
        for _ in range(230)
    ]
    text = words(upload(auth_client, workbook.build(sheets)).text)
    assert len(re.findall(r"Row \d+:", text)) == 200
    assert "And 30 more problems." in text


def test_a_long_cell_is_not_echoed_whole(auth_client: FlaskClient) -> None:
    sheets = workbook.happy()
    # A name of the summary tab has no limit of its own.
    sheets["Portfolio Summary"][8][4] = "N" * 5000
    sheets["Portfolio Summary"][8][5] = "abc"
    html = upload(auth_client, workbook.build(sheets)).text
    assert "N" * 100 in html
    assert "N" * 400 not in html


@pytest.mark.parametrize(
    ("data", "name", "sentence"),
    [
        (b"date,type\n", "portfolio.xlsx", "This file is not an .xlsx workbook."),
        (b"date,type\n", "portfolio.csv", "This file is not an .xlsx workbook."),
        (
            b"x" * (10 * 1024 * 1024 + 1),
            "portfolio.xlsx",
            "The file is larger than 10 MB.",
        ),
    ],
)
def test_a_file_that_cannot_be_read_says_why(
    auth_client: FlaskClient, data: bytes, name: str, sentence: str
) -> None:
    response = upload(auth_client, data, name=name)
    assert sentence in words(response.text)
    assert "Nothing was imported." in words(response.text)


def test_a_good_workbook_under_another_extension_is_refused(
    auth_client: FlaskClient,
) -> None:
    response = upload(auth_client, workbook.build(), name="portfolio.xlsm")
    assert "This file is not an .xlsx workbook." in words(response.text)


def test_no_file_chosen(auth_client: FlaskClient) -> None:
    response = auth_client.post(
        "/import",
        data={"step": "check", **sent()},
        content_type="multipart/form-data",
    )
    assert "Choose the .xlsx file first." in words(response.text)


@pytest.mark.parametrize("size", [11, 30])
def test_a_request_far_too_large_gets_the_sentence_page(
    app: Flask, auth_client: FlaskClient, size: int
) -> None:
    response = upload(auth_client, b"x" * (size * 1024 * 1024))
    assert response.status_code == 413
    assert "The file is larger than 10 MB." in words(response.text)
    assert "Check this file" in response.text
    assert count(app, "instruments") == 0


def test_other_forms_keep_their_limit(auth_client: FlaskClient) -> None:
    response = auth_client.post(
        "/transactions/new", data={"remarks": "x" * (2 * 1024 * 1024)}
    )
    assert response.status_code == 413
    assert "10 MB" not in response.text


def test_the_upload_is_never_written_to_disk(
    auth_client: FlaskClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(*_args: object, **_kwargs: object) -> None:
        pytest.fail("the upload went to a temporary file")

    monkeypatch.setattr(tempfile.SpooledTemporaryFile, "rollover", refuse)
    monkeypatch.setattr(tempfile, "TemporaryFile", refuse)
    response = upload(auth_client, b"x" * (2 * 1024 * 1024))
    assert "This file is not an .xlsx workbook." in words(response.text)


def test_a_failure_while_reading_is_a_sentence_and_logs_no_content(
    auth_client: FlaskClient,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    def explode(*_args: object, **_kwargs: object) -> None:
        raise ArithmeticError("Orchid Bank 603")

    monkeypatch.setattr("routes.import_routes.parse_workbook", explode)
    with caplog.at_level(logging.DEBUG):
        response = upload(auth_client, workbook.build())
    assert response.status_code == 200
    assert "The workbook could not be read." in words(response.text)
    assert "ArithmeticError" in caplog.text
    assert "Orchid" not in caplog.text


# --- step 2: importing -------------------------------------------------------


def test_confirming_imports_and_shows_the_report(
    app: Flask, auth_client: FlaskClient
) -> None:
    response = confirm(auth_client, workbook.build())
    assert response.status_code == 302
    assert response.headers["Location"] == "/import/report"
    text = flashed(auth_client, response)
    assert "Spreadsheet imported." in text
    assert HAPPY_MATCH in text
    assert count(app, "transactions") == 10
    assert count(app, "import_runs") == 1
    assert backups(app) == []


def test_another_file_at_the_confirm_step_goes_back_to_the_first(
    app: Flask, auth_client: FlaskClient
) -> None:
    sheets = workbook.happy()
    sheets["Transactions"][1][3] = 101
    response = confirm(auth_client, workbook.build(sheets), checked=workbook.build())
    assert response.status_code == 200
    text = words(response.text)
    assert "That is not the file you checked, so nothing was imported." in text
    assert "Check this file" in text
    assert count(app, "instruments") == 0


def test_replacing_data_needs_the_box_ticked(
    app: Flask, auth_client: FlaskClient, two_markets: Portfolio
) -> None:
    response = confirm(auth_client, workbook.build())
    assert response.status_code == 200
    assert "tick the box to delete what is in the app" in words(response.text)
    assert count(app, "instruments") == 2
    assert backups(app) == []


def test_the_confirm_step_asks_before_deleting(
    app: Flask, auth_client: FlaskClient, two_markets: Portfolio
) -> None:
    response = upload(auth_client, workbook.build())
    text = words(response.text)
    assert "Import 10 transactions and 2 history rows" in text
    assert TICK in text
    assert re.search(r'<input[^>]+name="wipe"[^>]+required', response.text)
    assert "A backup is taken first" in text
    assert "before-import-" in text
    assert count(app, "instruments") == 2
    assert backups(app) == []


def test_replacing_data_takes_a_backup_first(
    app: Flask, auth_client: FlaskClient, two_markets: Portfolio
) -> None:
    response = confirm(auth_client, workbook.build(), wipe="yes")
    text = flashed(auth_client, response)
    assert "Spreadsheet imported." in text
    [backup] = backups(app)
    assert re.fullmatch(r"before-import-\d{8}-\d{6}\.sqlite3", backup.name)
    assert f"backups/{backup.name}" in text
    assert stat.S_IMODE(backup.stat().st_mode) == 0o600
    with closing(sqlite3.connect(backup)) as conn:
        names = {row[0] for row in conn.execute("SELECT name FROM instruments")}
    assert names == {"Orchid Bank", "Cobalt Cloud"}
    assert count(app, "instruments") == 6


def test_a_failed_import_keeps_what_was_there(
    app: Flask,
    auth_client: FlaskClient,
    two_markets: Portfolio,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    def explode(*_args: object) -> None:
        raise sqlite3.OperationalError("disk is full near Orchid Bank")

    monkeypatch.setattr(service, "_write", explode)
    response = confirm(auth_client, workbook.build(), wipe="yes")
    assert response.status_code == 200
    assert "The import failed and nothing was changed." in words(response.text)
    assert count(app, "instruments") == 2
    assert "Orchid" not in caplog.text


def test_no_backup_means_no_wipe(
    app: Flask,
    auth_client: FlaskClient,
    two_markets: Portfolio,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def full(*_args: object) -> None:
        raise OSError("No space left on device")

    monkeypatch.setattr("routes.import_routes.write_backup_before_import", full)
    response = confirm(auth_client, workbook.build(), wipe="yes")
    assert "The backup could not be written, so nothing was changed." in words(
        response.text
    )
    assert count(app, "instruments") == 2


# --- the report --------------------------------------------------------------


def test_the_report_before_any_import(auth_client: FlaskClient) -> None:
    html = auth_client.get("/import/report").text
    assert "Nothing has been imported yet." in words(html)
    assert 'href="/import"' in html


def test_the_report_of_a_matching_import(auth_client: FlaskClient) -> None:
    html = imported(auth_client)
    text = words(html)
    assert HAPPY_MATCH in text
    assert "Instruments 6" in text
    assert "Blank template rows skipped: Stock Summary 1, " in text
    assert "Transactions USD 2" in text
    assert "Tickers are checked on the first price refresh." in text
    assert "Formulas from your spreadsheet" in text
    assert (
        "These show how the spreadsheet converts currencies and totals cash. Send "
        "them to whoever maintains this app so its figures can be matched."
    ) in text
    pre = re.search(r"<pre[^>]*>(.*?)</pre>", html, re.S)
    assert pre
    assert "Ref B1: =GOOGLEFINANCE(&#34;CURRENCY:USDSGD&#34;)" in pre[1]


def test_the_report_of_values_alone_has_no_formulas(
    auth_client: FlaskClient,
) -> None:
    sheets = workbook.happy()
    del sheets["Yrly"]
    sheets["Ref"][0][1] = 1.35
    sheets["Portfolio Summary"][3][1] = 10
    sheets["Portfolio Summary"][3][2] = 10
    sheets["Portfolio Summary"][4][1] = 10
    assert "Formulas from your spreadsheet" not in imported(auth_client, sheets)


def test_formula_text_is_escaped_and_kept_to_one_line(
    auth_client: FlaskClient,
) -> None:
    sheets = workbook.happy()
    sheets["Ref"][0][1] = '="</pre><script>x()</script>\nRef Z9: =1"'
    html = imported(auth_client, sheets)
    assert "<script>x()" not in html
    pre = re.search(r"<pre[^>]*>(.*?)</pre>", html, re.S)
    assert pre
    assert "&lt;/pre&gt;&lt;script&gt;x()&lt;/script&gt; Ref Z9" in pre[1]


def test_differences_are_listed_with_both_figures(
    app: Flask, auth_client: FlaskClient
) -> None:
    sheets = workbook.happy()
    sheets["Stock Summary"][1][1] = "Orchid <i>Bank</i>"
    for row in sheets["Transactions"][1:]:
        if str(row[2]).lower().startswith("orchid"):
            row[2] = "Orchid <i>Bank</i>"
    sheets["Stock Summary"][1][6] = 610
    html = imported(auth_client, sheets)
    text = words(html)
    assert "1 figure differs from the spreadsheet." in text
    assert "Everything matches" not in text
    assert "<i>Bank" not in html
    assert re.search(
        r'href="/instruments/\d+">Orchid &lt;i&gt;Bank&lt;/i&gt;</a>', html
    )
    assert "Stock Summary row 2" in text
    assert "App S$ 603.00" in text
    assert "Spreadsheet S$ 610.00" in text
    assert "Difference −S$ 7.00" in text
    # Money is what "Hide" masks.
    assert '<span class="amount-value">S$ 610.00</span>' in html


def test_a_row_that_parts_is_shown_though_the_totals_agree(
    auth_client: FlaskClient,
) -> None:
    sheets = workbook.happy()
    sheets["Transactions"][3][8] = 1006  # running cost after the third row
    text = words(imported(auth_client, sheets))
    assert "1 figure differs from the spreadsheet." in text
    assert "They first part at Transactions row 4." in text
    assert "The running cost differs there. App S$ 1,005.00" in text
    assert "Spreadsheet S$ 1,006.00" in text


def test_a_sales_gain_that_differs_is_shown(auth_client: FlaskClient) -> None:
    sheets = workbook.happy()
    sheets["Transactions"][6][9] = 9999
    text = words(imported(auth_client, sheets))
    assert "1 figure differs from the spreadsheet." in text
    assert "The gain from that sale differs there. App S$ 75.00" in text
    assert "Spreadsheet S$ 9,999.00" in text


def test_a_total_alone_can_differ(auth_client: FlaskClient) -> None:
    sheets = workbook.happy()
    sheets["Stock Summary"][1][6] = 603.004
    sheets["Stock Summary"][2][6] = 502.004
    text = words(imported(auth_client, sheets))
    assert "1 market total differs from the spreadsheet." in text
    assert "Everything matches" not in text
    assert "SGD total, cost" in text


def test_instruments_without_figures_are_said_not_compared(
    auth_client: FlaskClient,
) -> None:
    sheets = workbook.happy()
    for summary, trades in (
        ("Stock Summary GBP", "Transactions GBP"),
        ("Stock Summary TWD", "Transactions TWD"),
    ):
        sheets[summary][1][5:9] = [None] * 4
        sheets[trades][1][7:9] = [None] * 2
    text = words(imported(auth_client, sheets))
    assert "3 instruments and" in text
    assert (
        "2 instruments could not be compared because the spreadsheet shows no "
        "figures for them."
    ) in text


def test_a_total_changed_by_an_adjustment_is_listed_as_changed(
    auth_client: FlaskClient,
) -> None:
    sheets = workbook.happy()
    sheets["Transactions"][6][3] = 101
    sheets["Transactions"][6][7] = -1
    text = words(imported(auth_client, sheets))
    changed = text[text.index("Changed on import") : text.index("What was imported")]
    assert "SGD total, realised gain" in changed
    assert "SGD total" not in text[: text.index("Changed on import")]


def test_a_long_report_shows_the_first_50_of_each_market(
    auth_client: FlaskClient,
) -> None:
    sheets = workbook.happy()
    sheets["Stock Summary"][1:1] = [
        ["Growth", f"Fern Holding {n:03}", None, None, None, 0, 5, 0, 0]
        for n in range(73)
    ]
    text = words(imported(auth_client, sheets))
    assert "73 figures differ from the spreadsheet." in text
    assert "Fern Holding 049" in text
    assert "Fern Holding 050" not in text
    assert "And 23 more differences in SGD." in text


def awkward() -> workbook.Sheets:
    """A crypto row, and a sell of one more than is held."""
    sheets = workbook.happy()
    sheets["Transactions"][6][3] = 101
    sheets["Stock Summary"].insert(
        1,
        ["Growth", "Bitby <i>Coin</i>", None, None, None, 1, 1, 0, 0, "Crypto"],
    )
    return sheets


def test_the_check_step_says_what_will_be_changed(auth_client: FlaskClient) -> None:
    html = upload(auth_client, workbook.build(awkward())).text
    text = words(html)
    assert "What will be changed" in text
    assert "Bitby &lt;i&gt;Coin&lt;/i&gt; is crypto, so it is left out" in html
    assert "Stock Summary row 2" in text
    assert "Transactions row 7" in text
    assert "so 100 are imported." in text
    assert html.index("What will be changed") < html.index('value="confirm"')


def test_the_report_lists_what_was_changed_on_import(
    auth_client: FlaskClient,
) -> None:
    html = imported(auth_client, awkward())
    text = words(html)
    # Orchid Bank's figures differ only because its sell was reduced.
    assert (
        "Everything matches the spreadsheet apart from what was changed on import: "
        "5 instruments and 10 transaction rows compared."
    ) in text
    changed = text[text.index("Changed on import") : text.index("What was imported")]
    assert "is crypto, so it is left out" in changed
    assert "so 100 are imported." in changed
    assert "Units, Stock Summary row 3" in changed
    assert "Spreadsheet 60" in changed
    assert re.search(r'href="/instruments/\d+">Orchid Bank</a>', html)
    assert "<i>Coin" not in html


def test_nothing_changed_has_no_such_heading(auth_client: FlaskClient) -> None:
    assert "What will be changed" not in upload(auth_client, workbook.build()).text
    assert "Changed on import" not in imported(auth_client)


def test_a_great_many_changes_are_counted_past_200(
    auth_client: FlaskClient,
) -> None:
    sheets = workbook.happy()
    sheets["Stock Summary"][1:1] = [
        ["Growth", f"Coin {n:03}", None, None, None, 0, 0, 0, 0, "Crypto"]
        for n in range(230)
    ]
    text = words(upload(auth_client, workbook.build(sheets)).text)
    assert "Coin 199 is crypto" in text
    assert "Coin 200 is crypto" not in text
    assert "And 30 more changes." in text


LEFT_OUT = "Crypto holdings are left out."
INCLUDED = "Crypto holdings are included."


def hidden(html: str, name: str) -> str:
    found = re.search(rf'type="hidden" name="{name}" value="([^"]*)"', html)
    assert found, name
    return found[1]


def crypto_box(html: str) -> str:
    found = re.search(
        r'<input[^>]+type="checkbox"[^>]+name="leave_out_crypto"[^>]*>', html
    )
    assert found
    return found[0]


def test_the_page_offers_to_leave_crypto_out(auth_client: FlaskClient) -> None:
    html = auth_client.get("/import").text
    assert "checked" in crypto_box(html)
    text = words(html)
    assert "Leave out crypto holdings" in text
    assert (
        "Holdings whose category is Crypto, with their transactions and cash entries."
        in text
    )
    # What an unticked box sends: nothing of its own.
    assert hidden(html, "leave_out_crypto") == "no"


@pytest.mark.parametrize(
    ("fields", "sentence", "choice"),
    [
        ({}, LEFT_OUT, "yes"),
        ({"leave_out_crypto": "yes"}, LEFT_OUT, "yes"),
        ({"leave_out_crypto": "no"}, INCLUDED, "no"),
    ],
)
def test_the_check_step_says_which_choice_was_made(
    auth_client: FlaskClient, fields: dict[str, str], sentence: str, choice: str
) -> None:
    html = upload(auth_client, workbook.build(awkward()), **fields).text
    assert sentence in words(html)
    assert (LEFT_OUT in words(html)) != (INCLUDED in words(html))
    assert hidden(html, "leave_out_crypto") == choice
    assert hidden(html, "checked_leave_out_crypto") == choice


@pytest.mark.parametrize(
    ("choice", "sentence", "instruments"),
    [
        ("yes", "Crypto holdings were left out.", 6),
        ("no", "Crypto holdings were included.", 7),
    ],
)
def test_either_choice_is_imported_and_reported(
    app: Flask,
    auth_client: FlaskClient,
    choice: str,
    sentence: str,
    instruments: int,
) -> None:
    response = confirm(
        auth_client,
        workbook.build(awkward()),
        leave_out_crypto=choice,
        checked_leave_out_crypto=choice,
    )
    assert response.status_code == 302
    assert sentence in words(flashed(auth_client, response))
    assert count(app, "instruments") == instruments


@pytest.mark.parametrize(("checked", "sent_choice"), [("yes", "no"), ("no", "yes")])
def test_a_changed_choice_at_the_confirm_step_goes_back_to_the_first(
    app: Flask, auth_client: FlaskClient, checked: str, sent_choice: str
) -> None:
    response = confirm(
        auth_client,
        workbook.build(awkward()),
        leave_out_crypto=sent_choice,
        checked_leave_out_crypto=checked,
    )
    assert response.status_code == 200
    text = words(response.text)
    assert (
        "The crypto choice is not the one you checked, so nothing was imported." in text
    )
    assert "Check this file" in text
    assert ("checked" in crypto_box(response.text)) == (sent_choice == "yes")
    assert count(app, "instruments") == 0


def test_without_crypto_the_choice_is_not_spoken_of(
    app: Flask, auth_client: FlaskClient
) -> None:
    for choice in ("yes", "no"):
        text = words(
            upload(auth_client, workbook.build(), leave_out_crypto=choice).text
        )
        assert LEFT_OUT not in text
        assert INCLUDED not in text
    response = confirm(
        auth_client,
        workbook.build(),
        leave_out_crypto="no",
        checked_leave_out_crypto="no",
    )
    report = words(flashed(auth_client, response))
    assert "Crypto holdings" not in report
    assert count(app, "instruments") == 6


def test_the_problems_page_keeps_the_box_as_it_was(auth_client: FlaskClient) -> None:
    sheets = awkward()
    sheets["Stock Summary"][1][0] = None  # a problem only if the row is read
    html = upload(auth_client, workbook.build(sheets), leave_out_crypto="no").text
    assert "The Category in column A is blank." in words(html)
    assert "checked" not in crypto_box(html)


def test_what_the_sheet_did_not_give_is_counted(auth_client: FlaskClient) -> None:
    sheets = workbook.happy()
    sheets["Stock Summary"][1][6] = "#N/A"
    text = words(imported(auth_client, sheets))
    assert "1 figure was not available in the spreadsheet" in text
