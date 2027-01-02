"""Other holdings and CPF: the page that lists both, and their forms."""

from __future__ import annotations

import secrets
import sqlite3
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Any

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask.typing import ResponseReturnValue
from werkzeug.wrappers import Response

from domain.holdings import OLD_AFTER, rates_to_base
from domain.net_worth import Bucket, converted, is_stale, net_worth
from repository import markets, other_assets
from repository.other_assets import (
    ACCOUNTS,
    KINDS,
    RetirementBalance,
    UnlistedFund,
)
from routes import other_assets_form as forms
from routes import saving
from routes.cash_form import finer_than_cents
from routes.portfolio import UNSENDABLE, Rate, plain, today
from setup.auth import login_required
from setup.db import get_db

bp = Blueprint("other_assets", __name__)

_LARGEST_ID = 2**63 - 1


def currency_symbols(conn: sqlite3.Connection) -> dict[str, str]:
    """The currencies a fund may be in, S$ first, each with its symbol."""
    return markets.symbols_by_currency(conn)


@dataclass(frozen=True)
class FundRow:
    fund: UnlistedFund
    symbol: str
    in_base: Bucket | None  # None without an exchange rate
    stale: bool

    @property
    def pct(self) -> Decimal | None:
        """The gain against cost, in the fund's own currency."""
        fund = self.fund
        return (fund.value - fund.cost) / fund.cost if fund.cost else None


@dataclass(frozen=True)
class Group:
    """The holdings of one type. ``total`` is None when none can be counted."""

    label: str
    rows: list[FundRow]
    total: Bucket | None


@dataclass(frozen=True)
class BalanceRow:
    balance: RetirementBalance
    stale: bool


@bp.get("/other-assets")
@login_required
def index() -> ResponseReturnValue:
    conn = get_db()
    day_now = today()
    symbols = currency_symbols(conn)
    funds = other_assets.funds(conn)
    balances = other_assets.balances(conn)
    found = rates_to_base(conn, {fund.currency for fund in funds})
    rates = {currency: rate for currency, (rate, _) in found.items()}
    used = [
        Rate(symbols.get(currency, currency), rate, day, day_now - day > OLD_AFTER)
        for currency, (rate, day) in sorted(found.items())
        if day is not None
    ]
    fund_rows = []
    for fund in funds:
        made = converted(fund, rates)
        fund_rows.append(
            FundRow(
                fund,
                symbols.get(fund.currency, fund.currency),
                made[0] if made else None,
                is_stale(fund.as_of, day_now),
            )
        )
    nothing = Bucket(Decimal(0), Decimal(0))
    worth = net_worth(nothing, funds, balances, Decimal(0), rates, day_now)
    totals = dict(worth.kinds)
    groups = [
        Group(label, rows, totals.get(kind))
        for kind, label in KINDS.items()
        if (rows := [row for row in fund_rows if row.fund.kind == kind])
    ]
    return render_template(
        "other_assets.html",
        groups=groups,
        funds=fund_rows,
        balances=[BalanceRow(b, is_stale(b.as_of, day_now)) for b in balances],
        worth=worth,
        rates=used,
    )


@dataclass(frozen=True)
class Kind:
    """What the forms of an other holding and of a balance do differently."""

    noun: str
    template: str
    get: Callable[[sqlite3.Connection, int], Any]
    evaluate: Callable[..., tuple[Any, dict[str, str]]]
    fields: Callable[[Any], dict[str, str]]
    add: Callable[[sqlite3.Connection, Any], int]
    update: Callable[[sqlite3.Connection, Any], None]
    delete: Callable[[sqlite3.Connection, int], None]
    deleted: str  # what marks the undo entry
    amounts: tuple[tuple[str, str], ...]  # form field and attribute
    blank: Mapping[str, str]


FUND = Kind(
    "Holding",
    "fund_form.html",
    other_assets.get_fund,
    lambda conn, form, editing: forms.evaluate_fund(
        conn, form, currency_symbols(conn), editing
    ),
    forms.fund_fields,
    other_assets.add_fund,
    other_assets.update_fund,
    other_assets.delete_fund,
    forms.DELETED_FUND,
    (("cost", "cost"), ("value", "value")),
    {"currency": "SGD", "kind": "fund"},
)
BALANCE = Kind(
    "Balance",
    "balance_form.html",
    other_assets.get_balance,
    forms.evaluate_balance,
    forms.balance_fields,
    other_assets.add_balance,
    other_assets.update_balance,
    other_assets.delete_balance,
    forms.DELETED_BALANCE,
    (("amount", "amount"),),
    {},
)


def _form_page(
    kind: Kind,
    form: Mapping[str, str],
    errors: Mapping[str, str],
    editing: Any = None,
    *,
    deleting: bool = False,
) -> str:
    conn = get_db()
    symbols = currency_symbols(conn)
    # Said only while the field holds what it would be true of.
    held = {}
    if editing:
        for name, attribute in kind.amounts:
            finer = finer_than_cents(getattr(editing, attribute))
            if finer and form.get(name) == plain(finer[1]):
                held[name] = finer
    stored_name = None
    if editing:
        stored_name = editing.name if kind is FUND else editing.account
    symbol = "S$"
    if editing and kind is FUND:
        # Its own currency is offered whether or not a market still has it, so
        # that saving never changes it unasked.
        symbol = symbols.setdefault(editing.currency, editing.currency)
    return render_template(
        kind.template,
        form=form,
        errors=errors,
        editing=editing,
        deleting=deleting,
        held=held,
        symbol=symbol,
        symbols=symbols,
        kinds=KINDS,
        accounts=(*ACCOUNTS, forms.OTHER),
        max_name=forms.longest(forms.MAX_NAME, stored_name),
        max_remarks=forms.longest(
            forms.MAX_REMARKS, editing.remarks if editing else None
        ),
        version=forms.version(editing) if editing else None,
        submission_id=secrets.token_urlsafe(16),
        latest_date=today().isoformat(),
    )


def _found(kind: Kind, conn: sqlite3.Connection, item_id: int) -> Any:
    return kind.get(conn, item_id) if item_id <= _LARGEST_ID else None


def _item_or_404(kind: Kind, item_id: int) -> Any:
    found = _found(kind, get_db(), item_id)
    if found is None:
        abort(404)
    return found


def _new(kind: Kind) -> str:
    return _form_page(kind, {"as_of": today().isoformat()} | dict(kind.blank), {})


def _create(kind: Kind) -> ResponseReturnValue:
    if saving.submission_id() is None:
        return _form_page(kind, request.form, {"form": UNSENDABLE}), 400
    conn = get_db()
    # Nothing else may write between the check and the save.
    conn.execute("BEGIN IMMEDIATE")
    if answer := saving.repeated(conn):
        return answer
    item, errors = kind.evaluate(conn, request.form, None)
    if item is None:
        conn.rollback()
        return _form_page(kind, request.form, errors)
    kind.add(conn, item)
    return saving.finish(conn, url_for("other_assets.index"), f"{kind.noun} saved.")


def _refuse_stale(kind: Kind) -> Response:
    flash(
        f"This {kind.noun.lower()} was changed or removed since you opened this "
        "page. Open it again from the list.",
        "error",
    )
    return redirect(url_for("other_assets.index"))


def _change(kind: Kind, item_id: int, *, deleting: bool) -> ResponseReturnValue:
    conn = get_db()
    conn.execute("BEGIN IMMEDIATE")
    if answer := saving.repeated(conn):
        return answer
    row = _found(kind, conn, item_id)
    if saving.submission_id() is None:
        conn.rollback()
        if row is None:
            return _refuse_stale(kind)
        form = {} if deleting else kind.fields(row)
        errors = {"form": UNSENDABLE}
        return _form_page(kind, form, errors, row, deleting=deleting), 400
    if row is None or request.form.get("version") != forms.version(row):
        conn.rollback()
        return _refuse_stale(kind)
    back = url_for("other_assets.index")
    if deleting:
        undo = {
            "action": kind.deleted,
            "item": forms.snapshot(row),
            "twins": forms.namesakes(conn, row),
        }
        kind.delete(conn, item_id)
        return saving.finish(conn, back, f"{kind.noun} deleted.", undo)
    item, errors = kind.evaluate(conn, request.form, row)
    if item is None:
        conn.rollback()
        return _form_page(kind, request.form, errors, row)
    kind.update(conn, replace(item, id=row.id))
    return saving.finish(conn, back, f"{kind.noun} updated.")


@bp.get("/other-assets/funds/new")
@login_required
def new_fund() -> ResponseReturnValue:
    return _new(FUND)


@bp.post("/other-assets/funds/new")
@login_required
def create_fund() -> ResponseReturnValue:
    return _create(FUND)


@bp.get("/other-assets/funds/<int:item_id>/edit")
@login_required
def edit_fund(item_id: int) -> ResponseReturnValue:
    fund = _item_or_404(FUND, item_id)
    return _form_page(FUND, forms.fund_fields(fund), {}, fund)


@bp.post("/other-assets/funds/<int:item_id>/edit")
@login_required
def save_fund(item_id: int) -> ResponseReturnValue:
    return _change(FUND, item_id, deleting=False)


@bp.get("/other-assets/funds/<int:item_id>/delete")
@login_required
def confirm_delete_fund(item_id: int) -> ResponseReturnValue:
    return _form_page(FUND, {}, {}, _item_or_404(FUND, item_id), deleting=True)


@bp.post("/other-assets/funds/<int:item_id>/delete")
@login_required
def delete_fund(item_id: int) -> ResponseReturnValue:
    return _change(FUND, item_id, deleting=True)


@bp.get("/other-assets/balances/new")
@login_required
def new_balance() -> ResponseReturnValue:
    return _new(BALANCE)


@bp.post("/other-assets/balances/new")
@login_required
def create_balance() -> ResponseReturnValue:
    return _create(BALANCE)


@bp.get("/other-assets/balances/<int:item_id>/edit")
@login_required
def edit_balance(item_id: int) -> ResponseReturnValue:
    balance = _item_or_404(BALANCE, item_id)
    return _form_page(BALANCE, forms.balance_fields(balance), {}, balance)


@bp.post("/other-assets/balances/<int:item_id>/edit")
@login_required
def save_balance(item_id: int) -> ResponseReturnValue:
    return _change(BALANCE, item_id, deleting=False)


@bp.get("/other-assets/balances/<int:item_id>/delete")
@login_required
def confirm_delete_balance(item_id: int) -> ResponseReturnValue:
    return _form_page(BALANCE, {}, {}, _item_or_404(BALANCE, item_id), deleting=True)


@bp.post("/other-assets/balances/<int:item_id>/delete")
@login_required
def delete_balance(item_id: int) -> ResponseReturnValue:
    return _change(BALANCE, item_id, deleting=True)
