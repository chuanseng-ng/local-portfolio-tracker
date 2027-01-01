"""Review findings about the Yahoo client: dates, errors, redirects, time limits."""

import datetime as dt
import io
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.request import Request

import pytest
from tests.feed.test_yahoo import Opener, answer

from feed import yahoo
from feed.base import BadQuote, FeedUnavailable, UnknownSymbol
from feed.yahoo import YahooFeed

# The day the canned answers are dated.
DAY = dt.date(2027, 1, 1)


def feed(body: bytes | str, today: dt.date = DAY) -> YahooFeed:
    return YahooFeed(opener=Opener(body), today=lambda: today)


@pytest.mark.parametrize("days", [-1, 0, 30])
def test_a_quote_of_about_now_is_taken(days: int) -> None:
    assert feed(answer(), DAY + dt.timedelta(days=days)).quote("AAPL").date == DAY


@pytest.mark.parametrize("days", [-2, 31, 400])
def test_a_quote_from_too_far_off_is_refused(days: int) -> None:
    with pytest.raises(BadQuote):
        feed(answer(), DAY + dt.timedelta(days=days)).quote("AAPL")


@pytest.mark.parametrize("code", ['"Not Found"', '"not found"'])
def test_only_not_found_is_an_unknown_symbol(code: str) -> None:
    body = f'{{"chart":{{"result":null,"error":{{"code":{code}}}}}}}'
    with pytest.raises(UnknownSymbol):
        feed(body).quote("NOPE")


@pytest.mark.parametrize(
    "body",
    [
        '{"chart":{"result":null,"error":{"code":"Too Many Requests"}}}',
        '{"chart":{"result":null,"error":{"code":"Unauthorized"}}}',
        '{"chart":{"result":null,"error":{}}}',
        '{"chart":{"result":null,"error":{"code":7}}}',
        '{"chart":{"result":null,"error":null}}',
    ],
)
def test_any_other_error_is_the_feed_out_of_reach(body: str) -> None:
    with pytest.raises(FeedUnavailable):
        feed(body).quote("AAPL")


@pytest.mark.parametrize("symbol", [".", "..", "^", "=", "-.-"])
def test_a_symbol_without_a_letter_or_digit_is_never_asked_about(symbol: str) -> None:
    opener = Opener(answer())
    with pytest.raises(UnknownSymbol):
        YahooFeed(opener=opener).quote(symbol)
    assert opener.requests == []


@pytest.mark.parametrize(
    "price", [b"1.23456789012345678901", b"1e13", b"1e-11", b"123456789012345678901"]
)
def test_a_price_beyond_reason_is_refused(price: bytes) -> None:
    with pytest.raises(BadQuote):
        feed(answer().replace(b"200.5", price)).quote("AAPL")


class _Redirecting(BaseHTTPRequestHandler):
    hits: list[str] = []

    def do_GET(self) -> None:
        self.hits.append(self.path)
        self.send_response(302)
        self.send_header("Location", "/elsewhere")
        self.end_headers()

    def log_message(self, *_args: object) -> None:
        pass


@pytest.fixture
def redirecting() -> Iterator[str]:
    _Redirecting.hits = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Redirecting)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}/"
    server.shutdown()
    server.server_close()


def test_a_redirect_is_not_followed(
    redirecting: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(yahoo, "_URL", redirecting + "{}")
    with pytest.raises(FeedUnavailable, match="302"):
        YahooFeed().quote("AAPL")
    assert _Redirecting.hits == ["/AAPL"]


def test_an_answer_that_never_comes_is_given_up_on() -> None:
    release = threading.Event()

    def opener(_request: Request, timeout: float) -> io.BytesIO:
        release.wait(5)
        return io.BytesIO(answer())

    began = time.monotonic()
    with pytest.raises(FeedUnavailable):
        YahooFeed(opener=opener, timeout=0.1).quote("AAPL")
    assert time.monotonic() - began < 2
    release.set()


def test_an_answer_that_trickles_is_given_up_on() -> None:
    class Trickle(io.BytesIO):
        reads = 0

        def read1(self, size: int | None = -1) -> bytes:
            self.reads += 1
            time.sleep(0.02)
            return b" "

    trickle = Trickle()
    with pytest.raises(FeedUnavailable):
        YahooFeed(opener=lambda *_a, **_k: trickle, timeout=0.1).quote("AAPL")
    # The reading itself stops too, not only the waiting for it.
    time.sleep(0.2)
    reads = trickle.reads
    time.sleep(0.1)
    assert trickle.reads == reads
