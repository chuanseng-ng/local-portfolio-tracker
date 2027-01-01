"""The configured time zone, and what day it is there."""

from dataclasses import replace
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

import pytest

from setup import clock
from setup.config import Config, ConfigError

HASH = f"scrypt:32768:8:1$salt${'0123abcd' * 16}"
ENV = {
    "PORTFOLIO_ADMIN_USERNAME": "a",
    "PORTFOLIO_ADMIN_PASSWORD_HASH": HASH,
    "PORTFOLIO_SECRET_KEY": "k",
}


def test_the_time_zone_defaults_to_singapore() -> None:
    assert Config.from_env(ENV).timezone == ZoneInfo("Asia/Singapore")
    blank = Config.from_env(ENV | {"PORTFOLIO_TIMEZONE": " "})
    assert blank.timezone == ZoneInfo("Asia/Singapore")


def test_the_time_zone_can_be_set() -> None:
    config = Config.from_env(ENV | {"PORTFOLIO_TIMEZONE": "Europe/London"})
    assert config.timezone == ZoneInfo("Europe/London")


@pytest.mark.parametrize(
    "name", ["Mars/Olympus", "Asia", "../etc/passwd", "/etc/localtime", "+08:00"]
)
def test_an_unknown_time_zone_stops_the_start(name: str) -> None:
    with pytest.raises(ConfigError, match="PORTFOLIO_TIMEZONE"):
        Config.from_env(ENV | {"PORTFOLIO_TIMEZONE": name})


def test_today_is_the_date_in_the_configured_zone(
    config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    moment = datetime(2026, 12, 31, 20, tzinfo=UTC)
    monkeypatch.setattr(clock, "utc_now", lambda: moment)
    assert clock.today(config) == date(2027, 1, 1)
    west = replace(config, timezone=ZoneInfo("America/Los_Angeles"))
    assert clock.today(west) == date(2026, 12, 31)
