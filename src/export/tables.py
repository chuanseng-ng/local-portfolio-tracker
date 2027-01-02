"""Which tables are exported, with which columns, in which order.

A column's ``key`` is its name in the query; for a table's own columns that is
the column's name, which a test holds against the schema.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from export.model import Kind, Value
from repository.other_assets import KINDS


@dataclass(frozen=True)
class Column:
    key: str
    heading: str
    kind: Kind = "text"
    labels: Mapping[Value, str] | None = None  # how a stored value reads


@dataclass(frozen=True)
class Table:
    table: str
    name: str  # of its sheet
    file_name: str
    columns: Sequence[Column]
    query: str


_YES_NO: Mapping[Value, str] = {0: "No", 1: "Yes"}
_KIND_LABELS: Mapping[Value, str] = {key: label for key, label in KINDS.items()}
_SCOPE_LABELS: Mapping[Value, str] = {
    "all": "Holdings, other holdings and cash",
    "holdings": "Holdings only",
}
_CHANGE_LABELS: Mapping[Value, str] = {
    "left_out": "Left out",
    "sell_reduced": "Sell reduced",
    "running_total_typed_over": "Running total typed over",
    "as_of_replaced": "Date replaced",
    "ticker_corrected": "Ticker corrected",
}

# Of the instrument a row belongs to, so that a sheet reads on its own.
_INSTRUMENT = (
    Column("instrument", "Instrument"),
    Column("ticker", "Ticker"),
    Column("market_code", "Market"),
    Column("currency", "Currency"),
)
_INSTRUMENT_FIELDS = (
    "i.name AS instrument, i.ticker AS ticker, i.market_code AS market_code, "
    "m.currency AS currency "
)

TABLES = (
    Table(
        "instruments",
        "Instruments",
        "instruments.csv",
        (
            Column("id", "Instrument id", "whole"),
            Column("name", "Name"),
            Column("market_code", "Market"),
            Column("currency", "Currency"),
            Column("category", "Category"),
            Column("sector", "Sector"),
            Column("ticker", "Ticker"),
            Column("manual_price", "Your price", "amount"),
            Column("manual_price_date", "Your price dated", "date"),
            Column(
                "annual_dividend_per_unit",
                "Your yearly dividend per unit, as typed",
                "amount",
            ),
            Column("dividend_date", "Your dividend typed on", "date"),
            Column("archived", "Archived", labels=_YES_NO),
            Column("unlisted", "Not listed", labels=_YES_NO),
            Column("expired_on", "Expired on", "date"),
            Column("ticker_checked", "Ticker checked", labels=_YES_NO),
            Column("ticker_currency", "Ticker quoted in"),
            Column("last_fetch_failed_on", "Last price fetch failed on", "date"),
            Column("feed_dividend", "Feed yearly dividend per unit", "amount"),
            Column("feed_dividend_date", "Feed latest dividend on", "date"),
            Column("feed_dividend_count", "Feed dividend payments", "whole"),
            Column("feed_dividend_checked", "Feed dividends checked on", "date"),
            Column(
                "feed_dividend_unit_unknown",
                "Feed dividend unit unknown",
                labels=_YES_NO,
            ),
        ),
        "SELECT i.*, m.currency AS currency FROM instruments i "
        "JOIN markets m ON m.code = i.market_code ORDER BY i.id",
    ),
    Table(
        "transactions",
        "Transactions",
        "transactions.csv",
        (
            Column("id", "Transaction id", "whole"),
            Column("date", "Date", "date"),
            Column("type", "Type"),
            Column("instrument_id", "Instrument id", "whole"),
            *_INSTRUMENT,
            Column("units", "Units", "amount"),
            Column("price", "Price per unit", "amount"),
            Column("fees", "Fees", "amount"),
            Column("split_new", "Split new", "amount"),
            Column("split_old", "Split old", "amount"),
            Column("split_ratio", "Split ratio", "amount"),
            Column("remarks", "Notes"),
            Column("closing", "Closed as", labels={"expiry": "Expired"}),
            Column("created_at", "Recorded at (UTC)"),
        ),
        "SELECT t.*, " + _INSTRUMENT_FIELDS + "FROM transactions t "
        "JOIN instruments i ON i.id = t.instrument_id "
        "JOIN markets m ON m.code = i.market_code ORDER BY t.date, t.id",
    ),
    Table(
        "cash_entries",
        "Cash",
        "cash.csv",
        (
            Column("id", "Entry id", "whole"),
            Column("date", "Date", "date"),
            Column("flow", "Flow"),
            Column("sub_flow", "Kind"),
            Column("amount", "Amount (S$)", "amount"),
            Column("related_asset", "Related asset"),
            Column("conversion_ratio", "Conversion rate", "amount"),
            Column("remarks", "Notes"),
            Column("transaction_id", "Transaction id", "whole"),
            Column("link_role", "Written as"),
            *_INSTRUMENT,
        ),
        "SELECT c.*, " + _INSTRUMENT_FIELDS + "FROM cash_entries c "
        "LEFT JOIN transactions t ON t.id = c.transaction_id "
        "LEFT JOIN instruments i ON i.id = t.instrument_id "
        "LEFT JOIN markets m ON m.code = i.market_code ORDER BY c.date, c.id",
    ),
    Table(
        "manual_holdings",
        "Other holdings",
        "other-holdings.csv",
        (
            Column("id", "Holding id", "whole"),
            Column("name", "Name"),
            Column("kind", "Type", labels=_KIND_LABELS),
            Column("currency", "Currency"),
            Column("cost", "Cost", "amount"),
            Column("current_value", "Current value", "amount"),
            Column("as_of_date", "As of", "date"),
            Column("remarks", "Notes"),
        ),
        "SELECT * FROM manual_holdings ORDER BY id",
    ),
    Table(
        "retirement_balances",
        "CPF and SRS",
        "cpf-and-srs.csv",
        (
            Column("id", "Balance id", "whole"),
            Column("account", "Account"),
            Column("amount", "Amount (S$)", "amount"),
            Column("remarks", "Notes"),
            Column("as_of_date", "As of", "date"),
        ),
        "SELECT * FROM retirement_balances ORDER BY id",
    ),
    Table(
        "snapshots",
        "History",
        "history.csv",
        (
            Column("date", "Date", "date"),
            Column("cost", "Cost (S$)", "amount"),
            Column("value", "Value (S$)", "amount"),
            Column("cash", "Cash (S$)", "amount"),
            Column("unrealised", "Unrealised gain (S$)", "amount"),
            Column("realised", "Realised gain (S$)", "amount"),
            Column("dividends_collected", "Dividends collected (S$)", "amount"),
            Column(
                "expected_annual_dividends", "Expected yearly dividends (S$)", "amount"
            ),
            Column("scope", "Counts", labels=_SCOPE_LABELS),
        ),
        "SELECT * FROM snapshots ORDER BY date",
    ),
    Table(
        "snapshot_skips",
        "Skipped days",
        "skipped-days.csv",
        (
            Column("date", "Date", "date"),
            Column("currencies", "No exchange rate for"),
        ),
        "SELECT * FROM snapshot_skips ORDER BY date",
    ),
    Table(
        "prices",
        "Prices",
        "prices.csv",
        (
            Column("instrument_id", "Instrument id", "whole"),
            *_INSTRUMENT,
            Column("date", "Date", "date"),
            Column("price", "Price", "amount"),
            Column("source", "Source"),
        ),
        "SELECT p.*, " + _INSTRUMENT_FIELDS + "FROM prices p "
        "JOIN instruments i ON i.id = p.instrument_id "
        "JOIN markets m ON m.code = i.market_code ORDER BY p.instrument_id, p.date",
    ),
    Table(
        "fx_rates",
        "Exchange rates",
        "exchange-rates.csv",
        (
            Column("pair", "Pair"),
            Column("date", "Date", "date"),
            Column("rate", "Rate", "amount"),
        ),
        "SELECT * FROM fx_rates ORDER BY pair, date",
    ),
    Table(
        "markets",
        "Markets",
        "markets.csv",
        (
            Column("code", "Market"),
            Column("label", "Name"),
            Column("currency", "Currency"),
            Column("symbol", "Currency symbol"),
            Column("sort_order", "Order", "whole"),
            Column("hidden", "Hidden", labels=_YES_NO),
        ),
        "SELECT * FROM markets ORDER BY sort_order, code",
    ),
    # Of an import's record, only what it changed or left out: one row for each
    # item of the list, all of them.
    Table(
        "import_runs",
        "Import changes",
        "import-changes.csv",
        (
            Column("id", "Import", "whole"),
            Column("imported_at", "Imported at"),
            Column("file_name", "File"),
            Column("sheet", "Spreadsheet sheet"),
            Column("row", "Row", "whole"),
            Column("name", "Instrument"),
            Column("kind", "Change", labels=_CHANGE_LABELS),
            Column("message", "What happened"),
        ),
        "SELECT r.id, r.imported_at, r.file_name, "
        "json_extract(c.value, '$.sheet') AS sheet, "
        "json_extract(c.value, '$.row') AS row, "
        "json_extract(c.value, '$.name') AS name, "
        "json_extract(c.value, '$.kind') AS kind, "
        "json_extract(c.value, '$.message') AS message "
        "FROM import_runs r, json_each(r.adjustments) c ORDER BY r.id, c.key",
    ),
)

# Technical, or nothing of the owner's; see the plan for each.
EXCLUDED_TABLES = (
    "schema_migrations",
    "undo_entries",
    "form_submissions",
    "feed_runs",
    "import_sheet_figures",
    "settings",
    "fx_history_asked",
)
