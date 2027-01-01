"""The name the feed gives is cut to length and freed of control characters."""

import datetime as dt
import json

import pytest
from tests.feed.test_yahoo import Opener, answer

from feed.yahoo import YahooFeed


def named(**names: str) -> str:
    body = json.loads(answer())
    meta = body["chart"]["result"][0]["meta"]
    meta.pop("longName", None)
    meta.pop("shortName", None)
    meta.update(names)
    return json.dumps(body)


def name_of(body: str) -> str:
    feed = YahooFeed(opener=Opener(body), today=lambda: dt.date(2027, 1, 1))
    return feed.quote("AAPL").name


def test_a_long_name_is_cut_to_200_characters() -> None:
    assert name_of(named(longName="N" * 5000)) == "N" * 200


@pytest.mark.parametrize(
    ("given", "kept"),
    [
        ("Orchid\x00 Bank\x1b[31m\x7f", "Orchid Bank [31m"),
        ("Orchid\r\n\tBank\x85", "Orchid Bank"),
    ],
)
def test_control_characters_are_stripped(given: str, kept: str) -> None:
    assert name_of(named(longName=given)) == kept


def test_a_name_of_nothing_but_controls_gives_way_to_the_next() -> None:
    assert name_of(named(longName="\x00\x01", shortName="Orchid")) == "Orchid"
