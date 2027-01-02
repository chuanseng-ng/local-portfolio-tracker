"""Past daily rates from canned answers shaped like the chart endpoint's.

The shape is not verified against the real feed. All rates invented.
"""

import datetime as dt
import json
from decimal import Decimal
from typing import Any
from urllib.error import HTTPError

import pytest
from tests.feed.test_yahoo import Opener

from feed.base import BadQuote, DayClose, FeedUnavailable, UnknownSymbol
from feed.fake import FakeFeed
from feed.yahoo import YahooFeed

D = Decimal
START, END = dt.date(2025, 3, 27), dt.date(2025, 4, 2)


def at(year: int, month: int, day: int, hour: int = 0) -> int:
    return int(dt.datetime(year, month, day, hour, tzinfo=dt.UTC).timestamp())


def answer(
    timestamps: list[Any] | None, closes: list[Any] | None, **meta: Any
) -> bytes:
    fields = {"currency": "SGD", "exchangeTimezoneName": "Europe/London", **meta}
    result: dict[str, Any] = {"meta": fields, "indicators": {"quote": [{}]}}
    if timestamps is not None:
        result["timestamp"] = timestamps
        result["indicators"] = {"quote": [{"close": closes}]}
    return json.dumps({"chart": {"result": [result], "error": None}}).encode()


def ask(body: bytes | str | BaseException) -> tuple[DayClose, ...]:
    return YahooFeed(Opener(body)).closes("USDSGD=X", "SGD", START, END)


def test_the_request_names_the_symbol_and_the_two_ends() -> None:
    opener = Opener(answer(None, None))
    YahooFeed(opener).closes("USDSGD=X", "SGD", START, END)
    (request,) = opener.requests
    assert request.full_url == (
        "https://query1.finance.yahoo.com/v8/finance/chart/USDSGD%3DX"
        f"?period1={at(2025, 3, 26)}&period2={at(2025, 4, 4)}&interval=1d"
    )


def test_float_noise_is_rounded_to_six_places_half_up() -> None:
    body = answer([at(2025, 3, 28)], [1.3456785000000001])
    assert ask(body) == (DayClose(dt.date(2025, 3, 28), D("1.345679")),)


def test_a_day_is_dated_where_the_rate_is_kept_across_summer_time() -> None:
    # London midnight: 00:00 UTC before the clocks go forward on 30 March,
    # 23:00 UTC of the day before after.
    body = answer([at(2025, 3, 28), at(2025, 3, 30, 23)], [1.31, 1.32])
    assert [close.date for close in ask(body)] == [
        dt.date(2025, 3, 28),
        dt.date(2025, 3, 31),
    ]


def test_closes_that_are_no_rate_are_skipped() -> None:
    days = [at(2025, 3, day, 12) for day in (27, 28, 29, 30, 31)] + [
        at(2025, 4, 1, 12),
        at(2025, 4, 2, 12),
    ]
    closes = [None, 0, -1.3, "1.3", True, 1e99, 1.3]
    assert ask(answer(days, closes)) == (DayClose(END, D("1.300000")),)
    noted = answer([at(2025, 3, 28)], [float("nan")])
    assert ask(noted) == ()
    assert ask(answer([at(2025, 3, 28)], [1e-9])) == ()


def test_days_outside_the_range_go_and_a_repeated_day_keeps_the_last() -> None:
    days = [at(2025, 4, 2, 10), at(2025, 3, 26), at(2025, 4, 2, 12), at(2025, 4, 3)]
    assert ask(answer(days, [1.1, 1.2, 1.25, 1.3])) == (DayClose(END, D("1.250000")),)


def test_a_range_with_nothing_in_it_has_no_closes() -> None:
    assert ask(answer(None, None)) == ()


@pytest.mark.parametrize(
    "body",
    [
        answer([at(2025, 3, 28), at(2025, 3, 31)], [1.3]),
        answer([at(2025, 3, 28)], None),
        answer(["soon"], [1.3]),
        answer([10**30], [1.3]),
        answer([at(2025, 3, 28)], [1.3], currency="USD"),
        answer([at(2025, 3, 28)], [1.3], exchangeTimezoneName="Nowhere/Town"),
        b"<html>not this</html>",
        b'{"chart":{"result":null,"error":{"code":"Bad Request"}}}',
        b'{"chart":{"result":[],"error":null}}',
    ],
)
def test_an_unexpected_answer_is_a_bad_one(body: bytes) -> None:
    with pytest.raises(BadQuote):
        ask(body)


def test_an_unknown_symbol_and_no_answer_are_told_apart() -> None:
    url = "https://example.invalid/"
    with pytest.raises(UnknownSymbol):
        ask(HTTPError(url, 404, "no", None, None))  # type: ignore[arg-type]
    for failure in (
        HTTPError(url, 429, "slow down", None, None),  # type: ignore[arg-type]
        HTTPError(url, 500, "broken", None, None),  # type: ignore[arg-type]
        TimeoutError(),
        b'{"chart":{"error":{"code":"Too Many Requests"}}}',
    ):
        with pytest.raises(FeedUnavailable) as caught:
            ask(failure)
        assert not isinstance(caught.value, BadQuote)
    with pytest.raises(UnknownSymbol):
        ask(b'{"chart":{"error":{"code":"Not Found"}}}')
    with pytest.raises(UnknownSymbol):
        YahooFeed(Opener(b"")).closes("..", "SGD", START, END)


def http(code: int) -> HTTPError:
    return HTTPError("https://example.invalid/", code, "no", None, None)  # type: ignore[arg-type]


@pytest.mark.parametrize("code", [400, 401, 403, 422])
def test_a_refusal_of_past_rates_is_an_answer(code: int) -> None:
    with pytest.raises(BadQuote):
        ask(http(code))


@pytest.mark.parametrize("code", [408, 429, 500, 502, 503])
def test_a_limit_or_a_fault_of_the_feed_is_no_answer(code: int) -> None:
    with pytest.raises(FeedUnavailable) as caught:
        ask(http(code))
    assert not isinstance(caught.value, BadQuote)


def days(*closes: float) -> bytes:
    times = [at(2025, 3, 27 + n, 12) for n in range(len(closes))]
    return answer(times, list(closes))


def test_a_close_far_from_the_rest_is_left_out_and_logged_once(
    caplog: pytest.LogCaptureFixture,
) -> None:
    found = ask(days(1.30, 135.0, 1.31, 1e12, 1.32))
    assert [close.price for close in found] == [D("1.3"), D("1.31"), D("1.32")]
    assert [close.date.day for close in found] == [27, 29, 31]
    assert len(caplog.records) == 1
    assert "USDSGD=X" in caplog.text


def test_a_close_within_three_times_the_median_is_kept() -> None:
    found = ask(days(0.99, 2.97, 0.33, 0.99, 0.99))
    assert len(found) == 5
    assert len(ask(days(0.99, 2.98, 0.32, 0.99, 0.99))) == 3


def test_the_fake_answers_the_days_in_the_range_oldest_first() -> None:
    feed = FakeFeed(
        {},
        closes={"USDSGD=X": {END: D("1.2"), START: D("1.1"), dt.date.min: D(9)}},
    )
    assert feed.closes("USDSGD=X", "SGD", START, END) == (
        DayClose(START, D("1.1")),
        DayClose(END, D("1.2")),
    )
    assert feed.closes_calls == [("USDSGD=X", START, END)]
    assert feed.calls == []
    with pytest.raises(UnknownSymbol):
        feed.closes("GBPSGD=X", "SGD", START, END)
    with pytest.raises(FeedUnavailable):
        FakeFeed({}, unavailable=True).closes("USDSGD=X", "SGD", START, END)
