"""The "Refresh prices" button and the tags that go with fetching."""

import datetime as dt
import re
from dataclasses import replace
from decimal import Decimal

import pytest
from flask import Flask
from flask.testing import FlaskClient
from tests.conftest import today
from tests.routes.conftest import Portfolio
from tests.routes.test_summary_routes import visible_text

from domain import refresh
from feed.base import Quote
from feed.fake import FakeFeed
from main import create_app
from setup import clock
from setup.config import Config


def held(
    portfolio: Portfolio,
    name: str,
    ticker: str | None,
    *,
    price: str | None = "2",
    age_days: int = 0,
    manual: str | None = None,
    market: str = "SGD",
    checked: bool = False,
    failed: bool = False,
) -> int:
    new_id = portfolio.instrument(
        name, market, price=price, age_days=age_days, manual=manual
    )
    portfolio.txn(new_id, "Buy", "10", "1")
    portfolio.conn.execute(
        "UPDATE instruments SET ticker = ?, ticker_checked = ?, "
        "last_fetch_failed_on = ? WHERE id = ?",
        (ticker, checked, today().isoformat() if failed else None, new_id),
    )
    portfolio.conn.commit()
    return new_id


def use_feed(app: Flask, *symbols: str, unavailable: bool = False) -> FakeFeed:
    quotes = {s: Quote(s, s, "SGD", Decimal("3"), today()) for s in symbols}
    feed = FakeFeed(quotes, unavailable=unavailable)
    app.extensions["feed"] = feed
    return feed


def press(
    client: FlaskClient, sent: str = "a-form-submission-id", back: str = "/"
) -> str:
    response = client.post(
        "/prices/refresh",
        data={"submission_id": sent, "next": back},
        follow_redirects=True,
    )
    assert response.status_code == 200
    return response.text


def flashes(html: str) -> list[str]:
    found = re.findall(r'<div class="flash[^"]*" role="\w+">(.*?)</div>', html, re.S)
    return [" ".join(re.sub(r"<[^>]+>", "", one).split()) for one in found]


@pytest.mark.parametrize(
    ("count", "sentence"), [(1, "1 price updated."), (18, "18 prices updated.")]
)
def test_it_says_how_many_were_updated(
    app: Flask,
    auth_client: FlaskClient,
    portfolio: Portfolio,
    count: int,
    sentence: str,
) -> None:
    for n in range(count):
        held(portfolio, f"Name {n}", f"N{n}")
    use_feed(app, *(f"N{n}" for n in range(count)))
    assert flashes(press(auth_client)) == [sentence]


@pytest.mark.parametrize(
    ("failing", "named"),
    [
        (2, "Name A, Name B."),
        (5, "Name A, Name B, Name C, Name D, Name E."),
        (8, "Name A, Name B, Name C, Name D, Name E and 3 more."),
    ],
)
def test_it_names_what_could_not_be_fetched(
    app: Flask,
    auth_client: FlaskClient,
    portfolio: Portfolio,
    failing: int,
    named: str,
) -> None:
    held(portfolio, "Works", "OK")
    for letter in "ABCDEFGH"[:failing]:
        held(portfolio, f"Name {letter}", f"N{letter}")
    use_feed(app, "OK")
    assert flashes(press(auth_client)) == [
        f"1 price updated. {failing} could not be fetched: {named}"
    ]


def test_a_feed_out_of_reach(
    app: Flask, auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    held(portfolio, "Alpha", "ALP")
    use_feed(app, unavailable=True)
    html = press(auth_client)
    assert flashes(html) == [
        "The price feed could not be reached. Your prices are unchanged."
    ]
    assert 'role="alert"' in html


def test_too_soon_after_the_last_one(
    app: Flask,
    auth_client: FlaskClient,
    portfolio: Portfolio,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = [clock.utc_now()]
    monkeypatch.setattr(clock, "utc_now", lambda: now[0])
    held(portfolio, "Alpha", "ALP")
    feed = use_feed(app, "ALP")
    press(auth_client, "the-first-submission")
    now[0] += dt.timedelta(seconds=20)
    assert flashes(press(auth_client, "the-second-submission")) == [
        "Prices were refreshed less than a minute ago. Try again in 40 seconds."
    ]
    now[0] += dt.timedelta(seconds=39)
    assert flashes(press(auth_client, "the-third-submission-")) == [
        "Prices were refreshed less than a minute ago. Try again in 1 second."
    ]
    assert feed.calls == ["ALP"]


def test_while_another_refresh_runs(
    app: Flask, auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    held(portfolio, "Alpha", "ALP")
    feed = use_feed(app, "ALP")
    with refresh._RUNNING:
        assert flashes(press(auth_client)) == ["A refresh is already running."]
        # The same form again, as a double tap sends it.
        assert flashes(press(auth_client)) == ["A refresh is already running."]
    assert feed.calls == []


def test_with_the_feed_switched_off(config: Config) -> None:
    app = create_app(replace(config, feed="off"))
    app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)
    assert app.extensions["feed"] is None
    client = app.test_client()
    client.post(
        "/login", data={"username": "tester", "password": "not-a-real-password"}
    )
    assert flashes(press(client)) == ["The price feed is switched off."]


def test_with_no_ticker_anywhere(
    app: Flask, auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    held(portfolio, "Bond", None)
    assert flashes(press(auth_client)) == [
        "No holdings have a ticker, so there is nothing to refresh."
    ]


def test_a_form_sent_twice_refreshes_once(
    app: Flask,
    auth_client: FlaskClient,
    portfolio: Portfolio,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = [clock.utc_now()]
    monkeypatch.setattr(clock, "utc_now", lambda: now[0])
    held(portfolio, "Alpha", "ALP")
    feed = use_feed(app, "ALP")
    press(auth_client, "the-same-submission")
    assert flashes(press(auth_client, "the-same-submission")) == [
        "Prices were refreshed less than a minute ago. Try again in 60 seconds."
    ]
    now[0] += dt.timedelta(minutes=5)
    assert flashes(press(auth_client, "the-same-submission")) == [
        "This page was already submitted. Press Refresh prices again."
    ]
    assert feed.calls == ["ALP"]


def test_a_form_without_an_id_does_nothing(
    app: Flask, auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    held(portfolio, "Alpha", "ALP")
    feed = use_feed(app, "ALP")
    assert flashes(press(auth_client, "")) == [
        "This form could not be submitted. Reload the page and try again."
    ]
    assert feed.calls == []


@pytest.mark.parametrize(
    ("back", "location"),
    [
        ("/holdings/SGD?sort=gain", "/holdings/SGD?sort=gain"),
        ("https://example.invalid/", "/"),
        ("//example.invalid/", "/"),
        ("", "/"),
    ],
)
def test_it_goes_back_only_to_a_page_of_this_site(
    auth_client: FlaskClient, back: str, location: str
) -> None:
    response = auth_client.post(
        "/prices/refresh",
        data={"submission_id": "a-form-submission-id", "next": back},
    )
    assert (response.status_code, response.location) == (302, location)


def test_it_needs_a_login(client: FlaskClient) -> None:
    response = client.post("/prices/refresh")
    assert response.status_code == 302
    assert "/login" in response.location


def test_it_needs_a_csrf_token(csrf_app: Flask) -> None:
    client = csrf_app.test_client()
    csrf_app.config["WTF_CSRF_ENABLED"] = False
    client.post(
        "/login", data={"username": "tester", "password": "not-a-real-password"}
    )
    csrf_app.config["WTF_CSRF_ENABLED"] = True
    feed = use_feed(csrf_app)
    response = client.post(
        "/prices/refresh", data={"submission_id": "a-form-submission-id"}
    )
    assert response.status_code == 400
    assert feed.calls == []


@pytest.mark.parametrize("path", ["/", "/holdings/SGD?sort=gain"])
def test_the_button_is_a_plain_form(
    app: Flask, auth_client: FlaskClient, portfolio: Portfolio, path: str
) -> None:
    held(portfolio, "Alpha", "ALP")
    use_feed(app, "ALP")
    html = auth_client.get(path).text
    [form] = re.findall(r'<form[^>]*action="/prices/refresh".*?</form>', html, re.S)
    assert 'method="post"' in form
    assert 'type="submit" class="btn btn-secondary">Refresh prices</button>' in form
    assert 'name="csrf_token"' in form
    assert f'name="next" value="{path}"' in form
    assert "Prices have not been refreshed yet." in html
    # Sent as a browser without script sends it.
    sent = dict(re.findall(r'name="(\w+)" value="([^"]*)"', form))
    response = auth_client.post("/prices/refresh", data=sent, follow_redirects=True)
    assert flashes(response.text) == ["1 price updated."]
    assert response.request.full_path.rstrip("?") == path


def test_it_says_when_prices_were_last_refreshed(
    app: Flask,
    auth_client: FlaskClient,
    portfolio: Portfolio,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 00:05 on 1 January 2027 in Singapore.
    moment = dt.datetime(2026, 12, 31, 16, 5, tzinfo=dt.UTC)
    monkeypatch.setattr(clock, "utc_now", lambda: moment)
    held(portfolio, "Alpha", "ALP")
    use_feed(app, "ALP")
    html = press(auth_client)
    assert "Prices last refreshed 1 Jan 2027, 00:05." in visible_text(html)
    # A run that brought nothing in does not move the time on.
    moment += dt.timedelta(hours=1)
    use_feed(app, unavailable=True)
    html = press(auth_client, "the-second-submission")
    assert "Prices last refreshed 1 Jan 2027, 00:05." in visible_text(html)


def stale_since(days: int) -> str:
    day = today() - dt.timedelta(days=days)
    return f"stale since {day.day} {day:%b}"


@pytest.mark.parametrize("path", ["/holdings/SGD", "instrument"])
def test_a_failed_fetch_is_tagged_stale_since_its_latest_price(
    auth_client: FlaskClient, portfolio: Portfolio, path: str
) -> None:
    one = held(portfolio, "Alpha", "ALP", age_days=6, checked=True, failed=True)
    html = auth_client.get(f"/instruments/{one}" if path == "instrument" else path).text
    assert f'<span class="tag">{stale_since(6)}</span>' in html
    assert "price from" not in html


def test_manual_prices_and_tickerless_instruments_are_never_stale(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    held(portfolio, "Typed", "TYP", manual="3", checked=True, failed=True)
    held(portfolio, "Bond", None, age_days=6, failed=True)
    held(portfolio, "Blank", "", failed=True)
    html = auth_client.get("/holdings/SGD").text
    assert "stale since" not in html
    assert "not checked" not in html
    assert "stale" not in visible_text(auth_client.get("/").text)


def test_a_ticker_the_feed_has_not_answered_for_is_tagged(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    one = held(portfolio, "Alpha", "ALP")
    held(portfolio, "Bravo", "BRV", checked=True)
    for path in ("/holdings/SGD", f"/instruments/{one}"):
        html = auth_client.get(path).text
        # Once in the phone's list and once in the table, or once in all.
        expected = 2 if "holdings" in path else 1
        assert html.count('<span class="tag">ticker not checked</span>') == expected


def test_the_summary_says_how_many_prices_are_stale(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    held(portfolio, "Alpha", "ALP", age_days=4, checked=True, failed=True)
    day = today() - dt.timedelta(days=4)
    text = visible_text(auth_client.get("/").text)
    assert f"1 price is stale since {day.day} {day:%b %Y}." in text

    held(portfolio, "Bravo", "BRV", age_days=9, checked=True, failed=True)
    day = today() - dt.timedelta(days=9)
    text = visible_text(auth_client.get("/").text)
    assert f"2 prices are stale. The oldest is from {day.day} {day:%b %Y}." in text
    # Said once: not also as prices that are merely old.
    assert "price is from" not in text
    assert "out of date" not in text
