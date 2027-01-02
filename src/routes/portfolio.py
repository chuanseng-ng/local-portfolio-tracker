"""What the pages share. Positions are read by ``domain.holdings``."""

from __future__ import annotations

import re
import secrets
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from flask import current_app

from domain.ledger import Txn
from repository import feed_state
from setup import clock

# The one-time id a form is sent with, so that sending it twice acts once.
SUBMISSION_ID = re.compile(r"[A-Za-z0-9_-]{16,64}")
UNSENDABLE = "This form could not be submitted. Reload the page and try again."
MARKET_LABELS = {"SGD": "SGD", "USD": "USD", "GBP": "UK", "TWD": "TWD"}


@dataclass(frozen=True)
class Rate:
    """An exchange rate used on a page."""

    symbol: str
    rate: Decimal
    day: date
    old: bool  # old enough to warn about, as prices are


def today() -> date:
    """Today in the running app's ``PORTFOLIO_TIMEZONE``."""
    return clock.today(current_app.extensions["portfolio_config"])


def trade_total(txn: Txn) -> Decimal | None:
    """The money that changed hands; a split moves none."""
    match txn.type:
        case "Buy":
            return txn.units * txn.price + txn.fees
        case "Sell":
            return txn.units * txn.price - txn.fees
        case "Div":
            return txn.units * txn.price
        case _:
            return None


def plain(number: Decimal) -> str:
    """Plain digits with nothing rounded, fit to be typed back into a field."""
    text = format(number, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


@dataclass(frozen=True)
class RefreshPanel:
    """What the "Refresh prices" button is drawn with."""

    submission_id: str
    last: datetime | None  # when prices last came in, in the owner's zone


def refresh_panel(conn: sqlite3.Connection) -> RefreshPanel:
    zone = current_app.extensions["portfolio_config"].timezone
    at = feed_state.last_updated(conn)
    return RefreshPanel(secrets.token_urlsafe(16), at and at.astimezone(zone))
