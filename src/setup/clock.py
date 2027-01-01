"""What day it is where the portfolio's owner is.

The server's own zone is not used: a container usually runs on UTC, which is a
day behind Asia for the first hours of each day.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

from setup.config import Config


def utc_now() -> datetime:
    return datetime.now(UTC)


def today_in(zone: ZoneInfo) -> date:
    return utc_now().astimezone(zone).date()


def today(config: Config) -> date:
    """Today in ``PORTFOLIO_TIMEZONE``."""
    return today_in(config.timezone)
