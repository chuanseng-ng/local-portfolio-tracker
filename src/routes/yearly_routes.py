"""The yearly page: dividends and realised gains by year and market. Read only."""

from __future__ import annotations

from flask import Blueprint, current_app, render_template
from flask.typing import ResponseReturnValue

from domain import rate_history, yearly
from domain.conversion import BASE_CURRENCY, rate_book
from domain.holdings import OLD_AFTER, rates_to_base
from domain.ledger import Txn
from importer.service import database_is_empty
from repository import instruments, markets, transactions
from routes.portfolio import MARKET_LABELS, Rate, today
from setup.auth import login_required
from setup.db import get_db

bp = Blueprint("yearly", __name__)


@bp.get("/yearly")
@login_required
def index() -> ResponseReturnValue:
    conn = get_db()
    listed = markets.list_markets(conn)
    # Instrument by instrument as the summary reads them, whatever became of one.
    ledgers: list[tuple[str, list[Txn]]] = [
        (market.code, transactions.list_for_instrument(conn, instrument.id))
        for market in listed
        for instrument in instruments.list_by_market(
            conn, market.code, include_archived=True
        )
    ]
    # Each day's rate, as the summary converts.
    currencies = {market.code: market.currency for market in listed}
    book = rate_book(conn, currencies.values())
    report = yearly.report(
        ledgers, currencies, book, [market.code for market in listed]
    )

    day_now = today()
    symbols = {market.code: market.symbol for market in listed}
    # The latest rates that stood in for a day's.
    found = rates_to_base(conn, {currencies[code] for code in report.fallback})
    used = {
        currency: Rate(symbols[code], rate, day, day_now - day > OLD_AFTER)
        for code in report.fallback
        for currency, (rate, day) in found.items()
        if currency == currencies[code] and day is not None
    }
    return render_template(
        "yearly.html",
        report=report,
        this_year=day_now.year,
        symbols=symbols,
        labels=MARKET_LABELS,
        left_out_symbols=list(dict.fromkeys(symbols[c] for c in report.left_out)),
        converted=any(
            currencies[line.market_code] != BASE_CURRENCY
            and line.market_code not in report.left_out
            for year in report.years
            for line in year.lines
        ),
        rates=list(used.values()),
        looks=None
        if current_app.extensions["feed"] is None
        else rate_history.looking(
            conn, day_now, [currencies[code] for code in report.fallback]
        ),
        offer_import=not report.years and database_is_empty(conn),
    )
