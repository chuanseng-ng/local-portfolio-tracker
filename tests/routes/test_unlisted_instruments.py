"""Instruments not listed on an exchange, by hand and without script.

Every name, ticker and figure here is invented.
"""

import re
from datetime import timedelta
from decimal import Decimal

import pytest
from flask import Flask
from flask.testing import FlaskClient
from tests.conftest import today
from tests.routes.conftest import Portfolio, sent
from tests.routes.test_instrument_form import (
    NEW,
    add,
    confirmed,
    every,
    quoted,
    text_of,
    use_feed,
)
from tests.routes.test_other_assets_routes import long_date
from tests.routes.test_price_choice_routes import sentence

from domain.holdings import load_holding
from domain.refresh import refresh_prices
from feed.base import Quote
from repository import instruments, prices
from repository.instruments import Instrument

BOX = "Not listed on an exchange"
HINT = (
    "For private shares, bonds, savings bonds and anything else without a ticker. "
    "You type its price yourself."
)
NO_PRICE = "Enter a price, since this has no ticker."
TAG = re.compile(r'class="tag[^"]*">unlisted<')


def held_unlisted(portfolio: Portfolio, price: str = "1.05") -> int:
    """100 units of an unlisted note, bought at S$ 1.00."""
    number = portfolio.instrument("Quiet Note", manual=price)
    portfolio.conn.execute(
        "UPDATE instruments SET unlisted = 1 WHERE id = ?", (number,)
    )
    portfolio.txn(number, "Buy", "100", "1")
    return number


def with_ticker(portfolio: Portfolio) -> int:
    number = portfolio.instrument("Orchid Bank", price="12", manual="11", manual_age=3)
    portfolio.conn.execute(
        "UPDATE instruments SET ticker = 'ABCD.DEMO', ticker_checked = 1 WHERE id = ?",
        (number,),
    )
    portfolio.txn(number, "Buy", "100", "10")
    return number


def only(portfolio: Portfolio) -> Instrument:
    [found] = every(portfolio)
    return found


def edit(client: FlaskClient, number: int, **changes: str) -> str:
    data = {
        "name": "Orchid Bank",
        "category": "Growth",
        "sector": "",
        "ticker": "",
        "manual_price": "11",
        "annual_dividend_per_unit": "",
    }
    response = client.post(
        f"/instruments/{number}",
        data=data | sent() | changes,
        follow_redirects=True,
    )
    assert response.status_code == 200
    return response.text


def feed_prices(portfolio: Portfolio, number: int) -> int:
    found = portfolio.conn.execute(
        "SELECT count(*) FROM prices WHERE instrument_id = ? AND source = 'feed'",
        (number,),
    )
    return int(found.fetchone()[0])


# --- the add form -------------------------------------------------------------


def test_the_add_form_offers_the_choice_unticked(auth_client: FlaskClient) -> None:
    page = auth_client.get("/instruments/new").text
    box = re.search(r'<input type="checkbox"[^>]*name="unlisted"[^>]*>', page)
    assert box
    assert "checked" not in box[0]
    assert BOX in text_of(page)
    assert HINT in text_of(page)
    assert "will no longer be used" not in page


def test_ticked_saves_no_ticker_whatever_was_sent(
    app: Flask, auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    feed = use_feed(app, quoted())
    page = add(auth_client, unlisted="1", manual_price="1.05")
    assert "Instrument added." in page
    saved = only(portfolio)
    assert (saved.unlisted, saved.ticker) == (True, None)
    assert saved.manual_price == Decimal("1.05")
    assert feed.calls == []


def test_ticked_needs_no_look_up_even_of_a_wrong_ticker(
    app: Flask, auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    use_feed(app)
    add(auth_client, unlisted="1", ticker="!" * 30, manual_price="2")
    assert only(portfolio).ticker is None


@pytest.mark.parametrize("price", ["", "   "])
def test_ticked_requires_a_price(
    auth_client: FlaskClient, portfolio: Portfolio, price: str
) -> None:
    page = add(auth_client, unlisted="1", ticker="", manual_price=price)
    assert NO_PRICE in text_of(page)
    assert re.search(r'id="manual_price"[^>]*aria-invalid="true"', page, re.S)
    assert re.search(r'name="unlisted"[^>]*checked', page, re.S)
    assert every(portfolio) == []


def test_ticked_with_a_price_that_is_not_one(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    page = add(auth_client, unlisted="1", manual_price="0")
    assert NO_PRICE not in text_of(page)
    assert re.search(r'id="manual_price"[^>]*aria-invalid="true"', page, re.S)
    assert every(portfolio) == []


def test_unticked_with_no_ticker_stays_allowed(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    page = add(auth_client, ticker="", manual_price="")
    assert "Instrument added." in page
    assert only(portfolio).unlisted is False
    assert not TAG.search(page)


def test_a_value_that_is_not_the_boxs_is_unticked(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    add(auth_client, unlisted="0", ticker="", manual_price="")
    assert only(portfolio).unlisted is False


def test_the_form_still_needs_its_one_time_id(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    data = NEW | {"unlisted": "1", "manual_price": "1"}
    assert auth_client.post("/instruments/new", data=data).status_code == 400
    assert every(portfolio) == []
    once = data | sent()
    for _ in range(2):
        response = auth_client.post("/instruments/new", data=once)
        assert response.status_code == 302
    assert len(every(portfolio)) == 1


def test_it_needs_a_login_and_a_csrf_token(
    csrf_app: Flask, client: FlaskClient, portfolio: Portfolio
) -> None:
    data = NEW | sent() | {"unlisted": "1", "manual_price": "1"}
    assert client.post("/instruments/new", data=data).status_code == 302
    assert every(portfolio) == []
    assert csrf_app.test_client().post("/instruments/new", data=data).status_code == 400
    assert every(portfolio) == []


@pytest.mark.parametrize(
    ("ticked", "describes"),
    [("1", "manual_price-unlisted-hint"), ("", "manual_price-hint")],
)
def test_the_price_is_described_by_the_hint_that_is_shown(
    auth_client: FlaskClient, ticked: str, describes: str
) -> None:
    # A form refused for its name comes back as it was sent.
    page = add(auth_client, name="", ticker="", unlisted=ticked, manual_price="1")
    found = re.search(r'<input[^>]*id="manual_price"[^>]*>', page, re.S)
    assert found
    assert f'aria-describedby="{describes}"' in found[0]
    assert "The price of one unit. Only you change it." in text_of(page)


# --- the edit form ------------------------------------------------------------


def takes_over(page: str) -> str:
    """The warning under the box, as it reads: without the sentences hidden."""
    found = re.search(r'<div class="warning unlisted-only">(.*?)</div>', page, re.S)
    assert found
    # A hidden sentence runs up to the next one, or the end.
    hidden = (
        r"<span data-takes-over[^>]*\bhidden>(?:(?!data-takes-over).)*?</span>"
        r"\s*(?=<span data-takes-over|$)"
    )
    shown = re.sub(
        hidden,
        "",
        found[1].strip(),
        flags=re.S,
    )
    return " ".join(text_of(shown).split())


REMOVED = "The ticker ABCD.DEMO and its feed prices will be removed."
ENTER = "Enter the price to use from now on."


def test_the_edit_page_says_what_takes_over(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    number = with_ticker(portfolio)
    page = auth_client.get(f"/instruments/{number}").text
    day = long_date(today() - timedelta(days=3))
    assert takes_over(page) == (
        f"{REMOVED} Your price of S$ 11.00 from {day} will be used."
    )


def test_with_no_price_typed_it_asks_for_one(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    number = with_ticker(portfolio)
    portfolio.conn.execute(
        "UPDATE instruments SET manual_price = NULL, manual_price_date = NULL"
    )
    portfolio.conn.commit()
    page = auth_client.get(f"/instruments/{number}").text
    assert takes_over(page) == f"{REMOVED} {ENTER}"


@pytest.mark.parametrize(
    ("typed", "then"),
    [("", ENTER), ("14", "The price you have typed will be used.")],
)
def test_a_refused_form_speaks_of_the_price_it_holds(
    auth_client: FlaskClient, portfolio: Portfolio, typed: str, then: str
) -> None:
    number = with_ticker(portfolio)
    page = edit(
        auth_client,
        number,
        unlisted="1",
        manual_price=typed,
        annual_dividend_per_unit="x",
    )
    assert takes_over(page) == f"{REMOVED} {then}"


# --- one with no price, as the upgrade leaves some ----------------------------


def unpriced_unlisted(portfolio: Portfolio, *, expired: bool) -> int:
    number = portfolio.instrument("Quiet Note")
    portfolio.conn.execute(
        "UPDATE instruments SET unlisted = 1, expired_on = ? WHERE id = ?",
        ("2026-12-18" if expired else None, number),
    )
    portfolio.txn(number, "Buy", "100", "1")
    return number


@pytest.mark.parametrize("expired", [False, True])
def test_one_already_unlisted_with_no_price_can_be_edited(
    auth_client: FlaskClient, portfolio: Portfolio, expired: bool
) -> None:
    number = unpriced_unlisted(portfolio, expired=expired)
    page = edit(
        auth_client,
        number,
        name="Quieter Note",
        category="Dividend",
        sector="Bonds",
        unlisted="1",
        manual_price="",
    )
    assert "Details saved." in page
    saved = only(portfolio)
    assert (saved.name, saved.category, saved.sector) == (
        "Quieter Note",
        "Dividend",
        "Bonds",
    )
    assert (saved.unlisted, saved.manual_price) == (True, None)


@pytest.mark.parametrize("expired", [False, True])
def test_a_price_that_exists_cannot_be_cleared(
    auth_client: FlaskClient, portfolio: Portfolio, expired: bool
) -> None:
    number = unpriced_unlisted(portfolio, expired=expired)
    portfolio.conn.execute(
        "UPDATE instruments SET manual_price = '2', manual_price_date = '2026-12-01'"
    )
    portfolio.conn.commit()
    page = edit(auth_client, number, unlisted="1", manual_price="")
    assert NO_PRICE in text_of(page)
    assert only(portfolio).manual_price == Decimal("2")


@pytest.mark.parametrize(
    ("stored", "marked"), [(None, True), ("2", False)], ids=["no price", "priced"]
)
def test_the_form_says_when_the_price_may_be_left_blank(
    auth_client: FlaskClient, portfolio: Portfolio, stored: str | None, marked: bool
) -> None:
    number = unpriced_unlisted(portfolio, expired=False)
    portfolio.conn.execute("UPDATE instruments SET manual_price = ?", (stored,))
    portfolio.conn.commit()
    page = auth_client.get(f"/instruments/{number}").text
    assert ("data-price-optional" in page) is marked


# --- one that has also expired ------------------------------------------------


def test_an_unlisted_one_can_expire_and_come_back(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    number = held_unlisted(portfolio)
    expire = f"/instruments/{number}/expire"
    undo = f"/instruments/{number}/unexpire"

    def post(path: str, **more: str) -> str:
        found = re.search(r'name="version" value="([^"]+)"', auth_client.get(path).text)
        assert found
        data = {"version": found[1]} | sent() | more
        return auth_client.post(path, data=data, follow_redirects=True).text

    assert f'href="{expire}"' in auth_client.get(f"/instruments/{number}").text
    page = post(expire, date=today().isoformat())
    assert "Marked as expired." in page
    assert TAG.search(page)
    assert re.search(r'class="tag">expired ', page)
    assert "price-in-use" not in page
    assert f'href="{undo}"' in page
    listed = auth_client.get("/holdings/SGD?closed=1").text
    assert TAG.search(listed)
    assert re.search(r'class="tag">expired ', listed)

    page = post(undo)
    assert "Expiry undone." in page
    assert TAG.search(page)
    assert 'class="tag">expired ' not in page
    assert "price-in-use" in page
    assert f'href="{expire}"' in page


def test_ticking_clears_the_ticker_and_its_feed_prices(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    number = with_ticker(portfolio)
    page = edit(auth_client, number, unlisted="1", ticker="ABCD.DEMO")
    assert "Details saved." in page
    saved = only(portfolio)
    assert (saved.unlisted, saved.ticker, saved.ticker_checked) == (True, None, False)
    assert feed_prices(portfolio, number) == 0
    assert TAG.search(page)
    assert "will no longer be used" not in page


def test_ticking_without_a_price_changes_nothing(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    number = with_ticker(portfolio)
    page = edit(auth_client, number, unlisted="1", manual_price="")
    assert NO_PRICE in text_of(page)
    saved = only(portfolio)
    assert (saved.unlisted, saved.ticker) == (False, "ABCD.DEMO")
    assert feed_prices(portfolio, number) == 1
    # Sent without one, by the script: the field still holds it, so that
    # unticking does not lose the ticker unsaid.
    assert re.search(r'id="ticker"[^>]*value="ABCD.DEMO"', page, re.S)


def test_unticking_allows_none_or_asks_for_a_ticker_as_usual(
    app: Flask, auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    number = held_unlisted(portfolio)
    edit(auth_client, number, name="Quiet Note", manual_price="")
    assert only(portfolio).unlisted is False

    use_feed(app)
    page = edit(auth_client, number, name="Quiet Note", ticker="xyz")
    assert "No instrument was found for XYZ." in text_of(page)


# --- what is said of one ------------------------------------------------------


def test_it_is_tagged_on_its_page_and_in_the_list(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    number = held_unlisted(portfolio)
    # Once at the head of its page; in the list once for the phone's rows and
    # once for the desktop's table.
    for path, times in ((f"/instruments/{number}", 1), ("/holdings/SGD", 2)):
        page = auth_client.get(path).text
        assert len(TAG.findall(page)) == times, path
        assert "manual price</span>" not in page, path
        for absent in ("no price", "ticker not checked", "price from"):
            assert not re.search(rf'class="tag[^"]*">{absent}', page), path


def test_a_closed_one_keeps_the_tag(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    number = held_unlisted(portfolio)
    portfolio.txn(number, "Sell", "100", "1.05", day="2024-02-02")
    page = auth_client.get("/holdings/SGD?closed=1").text
    assert TAG.search(page)
    assert re.search(r'class="tag">closed<', page)


def test_the_price_in_use_says_the_feed_is_not_asked(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    number = held_unlisted(portfolio)
    assert sentence(auth_client, number) == (
        f"Using your price of S$ 1.05 from {long_date(today())}. "
        "This is not listed, so the price feed is not asked."
    )


def test_a_feed_price_left_behind_is_not_used(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    number = held_unlisted(portfolio)
    prices.set_price(portfolio.conn, number, today(), Decimal("9"), "feed")
    portfolio.conn.commit()
    found = instruments.get(portfolio.conn, number)
    assert found
    holding = load_holding(portfolio.conn, found, today())
    assert holding.valuation.market_value == Decimal("105.00")
    assert holding.unused is None
    assert "feed's" not in sentence(auth_client, number)


def test_an_old_typed_price_is_never_called_stale(portfolio: Portfolio) -> None:
    number = portfolio.instrument("Quiet Note", manual="1", manual_age=400)
    portfolio.conn.execute(
        "UPDATE instruments SET unlisted = 1, last_fetch_failed_on = '2026-01-01' "
        "WHERE id = ?",
        (number,),
    )
    portfolio.txn(number, "Buy", "1", "1")
    found = instruments.get(portfolio.conn, number)
    assert found
    holding = load_holding(portfolio.conn, found, today())
    assert (holding.stale, holding.old, holding.unchecked) == (False, False, False)


# --- the feed -----------------------------------------------------------------


def test_a_refresh_never_asks_for_one(app: Flask, portfolio: Portfolio) -> None:
    listed = with_ticker(portfolio)
    unlisted = held_unlisted(portfolio)
    # Even one that somehow has a ticker.
    portfolio.conn.execute(
        "UPDATE instruments SET ticker = 'HIDN.DEMO' WHERE id = ?", (unlisted,)
    )
    portfolio.conn.commit()
    feed = use_feed(app, Quote("ABCD.DEMO", "Orchid", "SGD", Decimal("13"), today()))

    result = refresh_prices(portfolio.conn, feed, today(), "manual")

    assert feed.calls == ["ABCD.DEMO"]
    assert (result.updated, result.failed) == (1, ())
    assert feed_prices(portfolio, unlisted) == 0
    assert feed_prices(portfolio, listed) >= 1


# --- yearly dividends ---------------------------------------------------------

OWN_BOX = "Use my figure instead of the price feed's"
OWN_HINT = "The figure you expect for one unit. The price feed is not asked for it."


def with_feed_dividend(portfolio: Portfolio, number: int) -> None:
    """The feed's answer: S$ 0.50 over two payments, the latest yesterday."""
    portfolio.conn.execute(
        "UPDATE instruments SET feed_dividend = '0.5', feed_dividend_date = ?, "
        "feed_dividend_count = 2, feed_dividend_checked = ? WHERE id = ?",
        (
            (today() - timedelta(days=1)).isoformat(),
            today().isoformat(),
            number,
        ),
    )
    portfolio.conn.commit()


def feed_dividend_columns(portfolio: Portfolio, number: int) -> tuple[object, ...]:
    row = portfolio.conn.execute(
        "SELECT feed_dividend, feed_dividend_date, feed_dividend_count, "
        "feed_dividend_checked, feed_dividend_unit_unknown "
        "FROM instruments WHERE id = ?",
        (number,),
    ).fetchone()
    return tuple(row)


@pytest.mark.parametrize("typed", [None, "0.2"])
def test_its_yearly_dividend_is_only_ever_the_typed_one(
    auth_client: FlaskClient, portfolio: Portfolio, typed: str | None
) -> None:
    number = held_unlisted(portfolio)
    portfolio.conn.execute(
        "UPDATE instruments SET annual_dividend_per_unit = ?", (typed,)
    )
    with_feed_dividend(portfolio, number)
    found = instruments.get(portfolio.conn, number)
    assert found
    holding = load_holding(portfolio.conn, found, today())
    assert holding.dividend.per_unit == (None if typed is None else Decimal(typed))
    assert holding.dividend.feed is None
    page = auth_client.get(f"/instruments/{number}").text
    assert "dividend-in-use" not in page
    assert "use_my_dividend" not in page


def test_nothing_is_said_of_a_unit_the_feed_did_not_name(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    number = held_unlisted(portfolio)
    portfolio.conn.execute("UPDATE instruments SET feed_dividend_unit_unknown = 1")
    portfolio.conn.commit()
    assert "dividend-in-use" not in auth_client.get(f"/instruments/{number}").text


def test_ticking_clears_the_feeds_dividend_figures(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    number = with_ticker(portfolio)
    with_feed_dividend(portfolio, number)
    page = auth_client.get(f"/instruments/{number}").text
    # Offered while listed, and put away by the box.
    assert re.search(
        r'<div class="col-12 listed-only">\s*<label class="check-line">\s*'
        r'<input type="checkbox" name="use_my_dividend"',
        page,
    )
    page = edit(auth_client, number, unlisted="1", annual_dividend_per_unit="0.2")
    assert "Details saved." in page
    assert feed_dividend_columns(portfolio, number) == (None, None, None, None, 0)
    assert "dividend-in-use" not in page
    assert OWN_BOX not in text_of(page)
    assert only(portfolio).annual_dividend_per_unit == Decimal("0.2")


def test_the_box_for_the_feeds_figure_counts_for_nothing_once_unlisted(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    number = with_ticker(portfolio)
    with_feed_dividend(portfolio, number)
    page = edit(auth_client, number, unlisted="1", use_my_dividend="1")
    assert "Details saved." in page


def test_adding_one_never_asks_for_dividends(
    app: Flask, auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    feed = use_feed(app, quoted())
    add(auth_client, unlisted="1", manual_price="1", **confirmed())
    saved = only(portfolio)
    assert feed.calls == []
    assert saved.feed_dividend is None
    assert saved.annual_dividend_per_unit == Decimal("0.6")


@pytest.mark.parametrize(
    ("ticked", "describes"),
    [
        ("1", "annual_dividend_per_unit-unlisted-hint"),
        ("", "annual_dividend_per_unit-hint"),
    ],
)
def test_the_dividend_is_described_by_the_hint_that_is_shown(
    auth_client: FlaskClient, ticked: str, describes: str
) -> None:
    page = add(auth_client, name="", ticker="", unlisted=ticked, manual_price="1")
    found = re.search(r'<input[^>]*id="annual_dividend_per_unit"[^>]*>', page, re.S)
    assert found
    assert f'aria-describedby="{describes}"' in found[0]
    assert OWN_HINT in text_of(page)
