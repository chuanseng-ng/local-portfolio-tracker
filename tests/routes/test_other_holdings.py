"""The type of an other-holdings entry, and the totals by type.

All names and figures invented.
"""

import re
from decimal import Decimal as D

import pytest
from flask.testing import FlaskClient
from tests.conftest import today
from tests.routes.conftest import Portfolio
from tests.routes.test_other_assets_routes import (
    add_balance,
    fund_form,
    funds,
    stamp,
    text_of,
)
from tests.routes.test_summary_net_worth import block, summary
from tests.routes.test_summary_routes import visible_text

from domain.net_worth import Bucket, net_worth
from repository import other_assets
from repository.other_assets import UnlistedFund

LABELS = (
    "Fund",
    "Private shares",
    "Property",
    "Fixed deposit",
    "Insurance policy",
    "Crypto",
    "Other",
)
# name, kind, currency, cost, value
SEVEN = (
    ("Harbour Fund", "fund", "SGD", "1000", "1200"),
    ("Atlas Fund", "fund", "USD", "50", "100"),
    ("Kite Holdings", "private_shares", "SGD", "5000", "7500"),
    ("Flat at Bay Road", "property", "SGD", "400000", "450000"),
    ("Steady Deposit", "fixed_deposit", "SGD", "10000", "10000"),
    ("Whole Life Plan", "insurance", "SGD", "3000", "2800"),
    ("Coin Jar", "crypto", "USD", "100", "200"),
    ("Old Stamps", "other", "SGD", "10.10", "20.20"),
)
# US$ 1 = S$ 1.30: Atlas is 65.00 and 130.00, Coin Jar 130.00 and 260.00.


def put(
    portfolio: Portfolio,
    name: str,
    kind: str,
    currency: str = "SGD",
    cost: str = "1",
    value: str = "1",
) -> int:
    entry = UnlistedFund(
        None, name, currency, D(cost), D(value), None, today(), kind=kind
    )
    number = other_assets.add_fund(portfolio.conn, entry)
    portfolio.conn.commit()
    return number


def put_all(portfolio: Portfolio) -> None:
    portfolio.rate("USD-SGD", "1.30")
    for entry in SEVEN:
        put(portfolio, *entry)


def headings(page: str) -> list[str]:
    return re.findall(r'<h3 class="asset-kind"[^>]*>(.*?)</h3>', page)


def subtotals(page: str) -> list[str]:
    found = re.findall(r'<p class="asset-subtotal">(.*?)</p>', page, re.S)
    return [visible_text(row) for row in found]


# --- the form -----------------------------------------------------------------


def test_the_add_form_asks_for_a_type_with_fund_chosen(
    auth_client: FlaskClient,
) -> None:
    page = auth_client.get("/other-assets/funds/new").text
    chosen = re.search(r'<select[^>]*name="kind"[^>]*>(.*?)</select>', page, re.S)
    assert chosen
    assert re.findall(r">\s*([^<>]+?)\s*</option>", chosen[1]) == list(LABELS)
    assert re.search(r'<option value="fund" selected>', chosen[1])
    assert re.search(r'<label[^>]*for="kind">Type</label>', page)
    assert "Add a holding" in page
    assert "Save holding" in page


def test_a_type_is_saved_edited_and_kept_in_the_date(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    response = auth_client.post(
        "/other-assets/funds/new", data=fund_form(kind="property")
    )
    assert response.status_code == 302
    [entry] = funds(portfolio)
    assert entry.kind == "property"
    assert "Holding saved." in text_of(auth_client)

    path = f"/other-assets/funds/{entry.id}/edit"
    assert '<option value="property" selected>' in auth_client.get(path).text
    data = fund_form(kind="insurance") | stamp(auth_client, path)
    assert auth_client.post(path, data=data).status_code == 302
    assert funds(portfolio)[0].kind == "insurance"
    assert "Holding updated." in text_of(auth_client)


@pytest.mark.parametrize("wrong", ["", "shares", "Fund", "fund' OR 1=1"])
def test_a_forged_type_is_refused(
    auth_client: FlaskClient, portfolio: Portfolio, wrong: str
) -> None:
    response = auth_client.post("/other-assets/funds/new", data=fund_form(kind=wrong))
    assert response.status_code == 200
    assert "Choose a type." in response.text
    assert funds(portfolio) == []
    number = put(portfolio, "Harbour Fund", "property")
    path = f"/other-assets/funds/{number}/edit"
    data = fund_form(kind=wrong) | stamp(auth_client, path)
    assert "Choose a type." in auth_client.post(path, data=data).text
    assert funds(portfolio)[0].kind == "property"


def test_names_are_unique_across_types(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    put(portfolio, "Harbour Growth Fund", "property")
    response = auth_client.post(
        "/other-assets/funds/new", data=fund_form(kind="crypto")
    )
    assert "A holding with this name already exists." in response.text
    assert len(funds(portfolio)) == 1


def test_a_deleted_entry_is_put_back_with_its_type(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    number = put(portfolio, "Coin Jar", "crypto")
    path = f"/other-assets/funds/{number}/delete"
    assert auth_client.post(path, data=stamp(auth_client, path)).status_code == 302
    page = auth_client.get("/other-assets").text
    assert "Holding deleted." in page
    token = re.search(r'name="token" value="([^"]+)"', page)
    assert token
    auth_client.post("/transactions/undo", data={"token": token[1]})
    assert [(f.name, f.kind) for f in funds(portfolio)] == [("Coin Jar", "crypto")]


# --- the page -----------------------------------------------------------------


def test_one_type_has_its_heading_and_no_subtotal(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    put(portfolio, "Flat", "property", cost="400000", value="450000")
    put(portfolio, "Shed", "property", cost="1000", value="900")
    page = auth_client.get("/other-assets").text
    assert headings(page) == ["Property"]
    assert subtotals(page) == []
    seen = text_of(auth_client)
    assert "Total in other holdings S$ 450,900.00" in seen
    assert "Outside the market you have S$ 450,900.00 in other holdings." in seen


def test_two_types_in_the_order_of_the_labels(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    put(portfolio, "Flat", "property", cost="400000", value="450000")
    put(portfolio, "Harbour Fund", "fund", cost="1000", value="1200")
    page = auth_client.get("/other-assets").text
    assert headings(page) == ["Fund", "Property"]
    assert subtotals(page) == [
        "Fund subtotal S$ 1,200.00 cost S$ 1,000.00",
        "Property subtotal S$ 450,000.00 cost S$ 400,000.00",
    ]
    assert "Total in other holdings S$ 451,200.00" in text_of(auth_client)


def test_all_seven_types_and_mixed_currencies(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    put_all(portfolio)
    page = auth_client.get("/other-assets").text
    assert headings(page) == list(LABELS)
    assert subtotals(page) == [
        "Fund subtotal S$ 1,330.00 cost S$ 1,065.00",
        "Private shares subtotal S$ 7,500.00 cost S$ 5,000.00",
        "Property subtotal S$ 450,000.00 cost S$ 400,000.00",
        "Fixed deposit subtotal S$ 10,000.00 cost S$ 10,000.00",
        "Insurance policy subtotal S$ 2,800.00 cost S$ 3,000.00",
        "Crypto subtotal S$ 260.00 cost S$ 130.00",
        "Other subtotal S$ 20.20 cost S$ 10.10",
    ]
    assert "Total in other holdings S$ 471,910.20" in text_of(auth_client)


def test_an_entry_without_a_rate_is_left_out_of_its_subtotal(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    put(portfolio, "Harbour Fund", "fund", value="100")
    put(portfolio, "Maple Fund", "fund", "TWD", value="999")
    put(portfolio, "Coin Jar", "crypto", "TWD", value="5")
    page = auth_client.get("/other-assets").text
    assert headings(page) == ["Fund", "Crypto"]
    # A type with nothing that can be counted has no figure to give.
    assert subtotals(page) == ["Fund subtotal S$ 100.00 cost S$ 1.00"]
    assert page.count("no exchange rate, left out") == 2


# --- the summary --------------------------------------------------------------


def test_the_summary_says_each_type_when_there_are_several(
    auth_client: FlaskClient, two_markets: Portfolio
) -> None:
    for entry in SEVEN:
        put(two_markets, *entry)
    add_balance(two_markets, amount="10")
    assert block(summary(auth_client)) == [
        "Listed holdings S$ 1,525.00",
        "Other holdings S$ 471,910.20",
        "of which Fund S$ 1,330.00",
        "of which Private shares S$ 7,500.00",
        "of which Property S$ 450,000.00",
        "of which Fixed deposit S$ 10,000.00",
        "of which Insurance policy S$ 2,800.00",
        "of which Crypto S$ 260.00",
        "of which Other S$ 20.20",
        "Total S$ 473,435.20",
        "CPF and SRS S$ 10.00",
        "Total with CPF and SRS S$ 473,445.20",
    ]


def test_one_type_is_one_line(auth_client: FlaskClient, portfolio: Portfolio) -> None:
    put(portfolio, "Flat", "property", value="10")
    assert block(summary(auth_client)) == [
        "Other holdings S$ 10.00",
        "Total S$ 10.00",
    ]


def test_left_out_and_stale_are_said_of_holdings(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    put(portfolio, "Maple Fund", "fund", "TWD")
    seen = visible_text(summary(auth_client))
    assert "1 other holding has no exchange rate and is left out." in seen


@pytest.mark.parametrize("kind", ["fund", "property"])
def test_the_type_changes_no_total(kind: str) -> None:
    entries = [
        UnlistedFund(
            None,
            name,
            currency,
            D(cost),
            D(value),
            None,
            today(),
            kind=kind if index else "fund",
        )
        for index, (name, _, currency, cost, value) in enumerate(SEVEN)
    ]
    nothing = Bucket(D(0), D(0))
    worth = net_worth(nothing, entries, [], D("5"), {"USD": D("1.30")}, today())
    assert worth.unlisted == Bucket(D("419205.10"), D("471910.20"))
    assert (worth.invested_cost, worth.invested_value) == (
        D("419210.10"),
        D("471915.20"),
    )


def test_every_new_figure_can_be_hidden(
    auth_client: FlaskClient, portfolio: Portfolio
) -> None:
    put_all(portfolio)
    for path in ("/other-assets", "/"):
        page = auth_client.get(path).text
        # Every S$ figure stands inside the span that "Hide" masks.
        bare = re.sub(r'<span class="amount-value">[^<]*</span>', "", page)
        for figure in ("450,000", "260.00"):
            assert figure not in bare, path
