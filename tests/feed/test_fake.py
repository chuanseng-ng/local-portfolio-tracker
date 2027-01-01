"""The stand-in feed of tests and demo mode."""

import datetime as dt
from decimal import Decimal

import pytest

from feed.base import Feed, FeedUnavailable, Quote, UnknownSymbol
from feed.fake import FakeFeed

QUOTE = Quote("ABC.SI", "Invented Co", "SGD", Decimal("1.25"), dt.date(2027, 1, 1))


def test_it_gives_the_quotes_it_was_given_and_notes_what_was_asked() -> None:
    fake = FakeFeed({"ABC.SI": QUOTE})
    feed: Feed = fake
    assert feed.quote("ABC.SI") == QUOTE
    with pytest.raises(UnknownSymbol):
        feed.quote("NOPE")
    assert fake.calls == ["ABC.SI", "NOPE"]


def test_it_can_be_out_of_reach() -> None:
    with pytest.raises(FeedUnavailable):
        FakeFeed({"ABC.SI": QUOTE}, unavailable=True).quote("ABC.SI")
