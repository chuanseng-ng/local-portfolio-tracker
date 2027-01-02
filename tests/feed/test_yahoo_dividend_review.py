"""Review findings about the dividends: currency, absurd numbers, the fallback."""

import datetime as dt
import io
from decimal import Decimal
from urllib.error import URLError
from urllib.request import Request

import pytest
from tests.feed.test_yahoo import http_error
from tests.feed.test_yahoo_dividends import AUGUST, NOVEMBER, body, paid, quote

from feed import yahoo
from feed.base import BadQuote, FeedUnavailable, Payment, UnknownSymbol
from feed.yahoo import YahooFeed

D = Decimal
DAY = dt.date(2026, 8, 15)


@pytest.fixture(autouse=True)
def on_the_day(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(yahoo, "_utc_today", lambda: dt.date(2027, 1, 1))


def entry(amount: str, currency: str | None = None, at: int = AUGUST) -> str:
    member = "" if currency is None else f',"currency":{currency}'
    return f'"{at}":{{"amount":{amount},"date":{at}{member}}}'


def events(*entries: str) -> str:
    return f'{{"dividends":{{{",".join(entries)}}}}}'


def test_a_payment_keeps_a_currency_that_is_not_the_quotes() -> None:
    found = quote(body(events(entry("0.5", '"USD"'))))
    assert found.dividends == (Payment(DAY, D("0.5"), "USD"),)


def test_a_payment_in_the_quotes_currency_needs_no_note_of_it() -> None:
    found = quote(body(events(entry("0.5", '"SGD"'))))
    assert found.dividends == (Payment(DAY, D("0.5")),)


@pytest.mark.parametrize(
    ("currency", "amount", "pounds"),
    [
        ('"GBP"', "0.125", "0.125"),
        ('"GBp"', "12.5", "0.125"),
        ('"GBX"', "12.5", "0.125"),
    ],
)
def test_a_pence_quote_takes_the_unit_the_payment_names(
    currency: str, amount: str, pounds: str
) -> None:
    text = body(events(entry(amount, currency)), currency="GBp", price="250")
    found = quote(text)
    assert found.dividends == (Payment(DAY, D(pounds)),)
    assert not found.dividends_unit_unknown


def test_pence_payments_of_another_quote_are_pounds() -> None:
    found = quote(body(events(entry("12.5", '"GBp"'))))
    assert found.dividends == (Payment(DAY, D("0.125"), "GBP"),)


@pytest.mark.parametrize(
    "entries",
    [
        (entry("12.5"),),
        (entry("12.5", "null"),),
        (entry("0.1", '"GBP"'), entry("12.5", at=NOVEMBER)),
    ],
)
def test_a_pence_quote_and_a_payment_of_no_unit(entries: tuple[str, ...]) -> None:
    found = quote(body(events(*entries), currency="GBp", price="250"))
    assert found.price == D("2.5")
    assert found.dividends is None
    assert found.dividends_unit_unknown


def test_a_pence_quote_without_payments_is_still_none_paid() -> None:
    found = quote(body("", currency="GBp", price="250"))
    assert found.dividends == ()
    assert not found.dividends_unit_unknown


@pytest.mark.parametrize("currency", ['"usd"', '""', "5", '["USD"]', '"ZAc"'])
def test_a_payment_in_an_unreadable_currency(currency: str) -> None:
    found = quote(body(events(entry("0.5", currency))))
    assert found.price == D("4.1")
    assert found.dividends is None
    assert not found.dividends_unit_unknown


@pytest.mark.parametrize(
    "number",
    ["9" * 5000, "1e99999999999999999999", "-1e99999999999999999999", "1e999999"],
    ids=["5000 digits", "huge exponent", "huge negative", "large exponent"],
)
@pytest.mark.parametrize("member", ["amount", "date"])
def test_an_absurd_number_spoils_only_the_dividends(number: str, member: str) -> None:
    values = {"amount": "0.1", "date": str(AUGUST)} | {member: number}
    fields = ",".join(f'"{key}":{value}' for key, value in values.items())
    found = quote(body(f'{{"dividends":{{"1":{{{fields}}}}}}}'))
    assert found.price == D("4.1")
    assert found.dividends is None


@pytest.mark.parametrize("price", ["9" * 5000, "1e99999999999999999999"])
def test_an_absurd_price_is_still_refused(price: str) -> None:
    with pytest.raises(BadQuote):
        quote(body(price=price))


class Refusing:
    """Refuses the request that asks for dividends, and answers the plain one."""

    def __init__(self, first: str | BaseException, second: str | BaseException) -> None:
        self.answers = [first, second]
        self.urls: list[str] = []

    def __call__(self, request: Request, timeout: float) -> io.BytesIO:
        self.urls.append(request.full_url)
        found = self.answers[len(self.urls) - 1]
        if isinstance(found, BaseException):
            raise found
        return io.BytesIO(found.encode())


REFUSED_RANGE = (
    '{"chart":{"result":null,"error":{"code":"Unprocessable Entity",'
    '"description":"range not allowed"}}}'
)


@pytest.mark.parametrize(
    "first",
    [http_error(400), http_error(422), http_error(500), REFUSED_RANGE, "not json"],
    ids=["400", "422", "500", "chart error", "garbage"],
)
def test_a_refused_request_falls_back_to_the_price_alone(
    first: str | BaseException,
) -> None:
    # The plain answer lists no dividends, which is not to say none were paid.
    opener = Refusing(first, body())
    found = YahooFeed(opener=opener).quote("HERON.SI")
    assert found.price == D("4.1")
    assert found.dividends is None
    assert [url.split("?")[1] for url in opener.urls] == [
        "range=2y&interval=1d&events=div",
        "range=5d&interval=1d",
    ]


def test_the_fallback_is_tried_once() -> None:
    opener = Refusing(http_error(400), http_error(500))
    with pytest.raises(FeedUnavailable, match="HTTP 500"):
        YahooFeed(opener=opener).quote("HERON.SI")
    assert len(opener.urls) == 2


@pytest.mark.parametrize(
    ("first", "raised"),
    [
        (http_error(404), UnknownSymbol),
        (http_error(429), FeedUnavailable),
        (http_error(302), FeedUnavailable),
        (URLError("no route"), FeedUnavailable),
        (TimeoutError("timed out"), FeedUnavailable),
        (
            '{"chart":{"result":null,"error":{"code":"Too Many Requests"}}}',
            FeedUnavailable,
        ),
        (
            '{"chart":{"result":null,"error":{"code":"Not Found"}}}',
            UnknownSymbol,
        ),
    ],
    ids=["404", "429", "redirect", "no route", "timeout", "limited", "not found"],
)
def test_no_fallback_where_a_second_request_could_not_help(
    first: str | BaseException, raised: type[Exception]
) -> None:
    opener = Refusing(first, body())
    with pytest.raises(raised):
        YahooFeed(opener=opener).quote("HERON.SI")
    assert len(opener.urls) == 1


def test_a_good_answer_is_asked_for_once() -> None:
    opener = Refusing(body(paid((AUGUST, "0.1"))), body())
    assert YahooFeed(opener=opener).quote("HERON.SI").dividends
    assert len(opener.urls) == 1
