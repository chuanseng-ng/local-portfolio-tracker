"""One market's positions, in that market's own currency."""

from __future__ import annotations

from collections.abc import Callable
from decimal import Decimal

from flask import Blueprint, abort, render_template, request
from flask.typing import ResponseReturnValue

from domain.bars import layout
from domain.holdings import Holding, load_market
from domain.summary import bucket_for_market
from repository import markets
from routes.portfolio import refresh_panel, today
from setup.auth import login_required
from setup.db import get_db

bp = Blueprint("holdings", __name__)

# ?sort= value -> column heading and the figure; figures sort largest first.
_FIGURES: dict[str, tuple[str, Callable[[Holding], Decimal | None]]] = {
    "units": ("Units", lambda h: h.valuation.position.units),
    "avg_cost": ("Average cost", lambda h: h.valuation.position.avg_cost),
    "price": ("Last price", lambda h: h.valuation.last_price),
    "value": ("Market value", lambda h: h.valuation.market_value),
    # A closed row shows what it realised, so it sorts by that.
    "gain": (
        "Unrealised",
        lambda h: h.valuation.position.realised if h.closed else h.valuation.unrealised,
    ),
}
SORTS = {"name": "Name"} | {key: label for key, (label, _) in _FIGURES.items()}


def _sorted(holdings: list[Holding], sort: str) -> list[Holding]:
    """``holdings`` arrive by name; those without the figure go last."""
    if sort not in _FIGURES:
        return holdings
    figure = _FIGURES[sort][1]
    known = [(number, h) for h in holdings if (number := figure(h)) is not None]
    known.sort(key=lambda pair: pair[0], reverse=True)
    return [h for _, h in known] + [h for h in holdings if figure(h) is None]


@bp.get("/holdings/<market_code>")
@login_required
def holdings(market_code: str) -> ResponseReturnValue:
    conn = get_db()
    listed = markets.list_markets(conn)
    market = next((m for m in listed if m.code == market_code), None)
    if market is None:
        abort(404)
    everything = load_market(conn, market.code, today())
    show_closed = request.args.get("closed") == "1"
    sort = request.args.get("sort", "name")
    if sort not in SORTS:
        sort = "name"
    shown = [h for h in everything if show_closed or not h.closed]
    # A rate of 1 keeps the totals in the market's currency.
    total = bucket_for_market(
        market.code, market.code, [h.valuation for h in everything], Decimal(1)
    )
    # One scale for the bars of everything still held on this page.
    held = [h for h in shown if not h.closed]
    drawn = layout(
        [(h.valuation.position.cost, h.valuation.market_value) for h in held]
    )
    return render_template(
        "holdings.html",
        market=market,
        bars={h.instrument.id: bar for h, bar in zip(held, drawn, strict=True)},
        labels=markets.labels(listed),
        tabs=[m for m in listed if not m.hidden],
        holdings=_sorted(shown, sort),
        bar_list=drawn,
        anything_priced=any(not h.unpriced for h in held),
        traded=bool(everything),
        closed_count=sum(h.closed for h in everything),
        show_closed=show_closed,
        sort=sort,
        sorts=SORTS,
        total=total,
        total_pct=total.unrealised / total.cost if total.cost else None,
        refresh=refresh_panel(conn),
    )
