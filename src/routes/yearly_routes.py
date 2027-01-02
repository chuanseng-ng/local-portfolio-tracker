"""The yearly page: dividends and realised gains by year and market. Read only."""

from __future__ import annotations

from flask import Blueprint, render_template
from flask.typing import ResponseReturnValue

from domain import yearly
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
    # The rates the summary converts with.
    found = rates_to_base(conn, {market.currency for market in listed})
    rates = {m.code: found[m.currency][0] for m in listed if m.currency in found}
    report = yearly.report(ledgers, rates, [market.code for market in listed])

    day_now = today()
    symbols = {market.code: market.symbol for market in listed}
    shown = {line.market_code for year in report.years for line in year.lines}
    used: dict[str, Rate] = {}  # by currency
    for market in listed:
        if market.code not in shown or market.currency not in found:
            continue
        rate, day = found[market.currency]
        if day is not None:
            old = day_now - day > OLD_AFTER
            used[market.currency] = Rate(market.symbol, rate, day, old)
    return render_template(
        "yearly.html",
        report=report,
        this_year=day_now.year,
        symbols=symbols,
        labels=MARKET_LABELS,
        left_out_symbols=list(dict.fromkeys(symbols[c] for c in report.left_out)),
        rates=list(used.values()),
        offer_import=not report.years and database_is_empty(conn),
    )
