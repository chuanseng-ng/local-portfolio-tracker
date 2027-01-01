"""A refresh that breaks down part-way says what it had already done."""

import pytest
from flask import Flask
from flask.testing import FlaskClient
from tests.conftest import today
from tests.routes.conftest import Portfolio
from tests.routes.test_refresh_routes import flashes, held, press

from feed.base import Quote


@pytest.mark.parametrize(
    ("good", "sentence"),
    [
        (1, "1 price was updated before it stopped."),
        (2, "2 prices were updated before it stopped."),
    ],
)
def test_it_does_not_say_the_prices_are_unchanged(
    app: Flask,
    auth_client: FlaskClient,
    portfolio: Portfolio,
    good: int,
    sentence: str,
) -> None:
    for name in ("Alpha", "Bravo", "Charlie")[: good + 1]:
        held(portfolio, name, name.upper())

    class Breaking:
        asked = 0

        def quote(self, symbol: str) -> Quote:
            self.asked += 1
            if self.asked > good:
                raise RuntimeError("boom")
            return Quote(symbol, symbol, "SGD", 2, today())  # type: ignore[arg-type]

    app.extensions["feed"] = Breaking()
    html = press(auth_client)
    assert flashes(html) == [f"The refresh stopped part-way. {sentence}"]
    assert 'role="alert"' in html
