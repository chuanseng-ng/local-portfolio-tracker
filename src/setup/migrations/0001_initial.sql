-- Initial schema. Amounts, units, prices and rates are decimal strings (TEXT);
-- dates are TEXT 'YYYY-MM-DD'.

CREATE TABLE markets (
    code       TEXT PRIMARY KEY,
    currency   TEXT NOT NULL,
    symbol     TEXT NOT NULL,
    sort_order INTEGER NOT NULL
);

INSERT INTO markets (code, currency, symbol, sort_order) VALUES
    ('SGD', 'SGD', 'S$', 1),
    ('USD', 'USD', 'US$', 2),
    -- London-listed funds priced in US dollars.
    ('GBP', 'USD', 'US$', 3),
    ('TWD', 'TWD', 'NT$', 4);

CREATE TABLE instruments (
    id                       INTEGER PRIMARY KEY,
    name                     TEXT NOT NULL,
    market_code              TEXT NOT NULL REFERENCES markets (code),
    category                 TEXT NOT NULL CHECK (
        category IN ('Dividend', 'Growth', 'Cold Storage', 'Archive', 'Cash')
    ),
    sector                   TEXT,
    ticker                   TEXT,
    manual_price             TEXT,
    -- When the manual price was typed; with none, it counts as current.
    manual_price_date        TEXT CHECK (
        manual_price_date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'
    ),
    annual_dividend_per_unit TEXT,
    archived                 INTEGER NOT NULL DEFAULT 0 CHECK (archived IN (0, 1)),
    UNIQUE (market_code, name COLLATE NOCASE)
);

CREATE TABLE transactions (
    -- Never used again, so that a page or an undo cannot reach another row.
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    date          TEXT NOT NULL CHECK (
        date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'
    ),
    type          TEXT NOT NULL CHECK (type IN ('Buy', 'Sell', 'Div', 'Split')),
    instrument_id INTEGER NOT NULL REFERENCES instruments (id),
    units         TEXT NOT NULL,
    price         TEXT NOT NULL,
    fees          TEXT NOT NULL DEFAULT '0',
    -- split_ratio is split_new / split_old, which are kept as they were typed.
    split_ratio   TEXT,
    split_new     TEXT,
    split_old     TEXT,
    remarks       TEXT,
    created_at    TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CHECK (
        type <> 'Split'
        OR (split_ratio IS NOT NULL AND split_new IS NOT NULL AND split_old IS NOT NULL)
    )
);

CREATE INDEX transactions_by_instrument ON transactions (instrument_id, date, id);
CREATE INDEX transactions_by_date ON transactions (date, id);

CREATE TABLE prices (
    instrument_id INTEGER NOT NULL REFERENCES instruments (id),
    date          TEXT NOT NULL CHECK (
        date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'
    ),
    price         TEXT NOT NULL,
    source        TEXT NOT NULL CHECK (source IN ('feed', 'manual')),
    PRIMARY KEY (instrument_id, date)
);

CREATE TABLE fx_rates (
    pair TEXT NOT NULL, -- for example 'USD-SGD'
    date TEXT NOT NULL CHECK (
        date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'
    ),
    rate TEXT NOT NULL,
    PRIMARY KEY (pair, date)
);

CREATE TABLE cash_entries (
    id               INTEGER PRIMARY KEY,
    date             TEXT NOT NULL CHECK (
        date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'
    ),
    flow             TEXT NOT NULL CHECK (flow IN ('Inflow', 'Outflow')),
    sub_flow         TEXT NOT NULL,
    amount           TEXT NOT NULL, -- in the base currency
    related_asset    TEXT,
    conversion_ratio TEXT,
    remarks          TEXT,
    -- Set when a transaction created the entry; it goes when that does.
    transaction_id   INTEGER REFERENCES transactions (id) ON DELETE CASCADE
);

CREATE TABLE manual_holdings (
    id            INTEGER PRIMARY KEY,
    name          TEXT NOT NULL,
    cost          TEXT NOT NULL,
    current_value TEXT NOT NULL,
    as_of_date    TEXT NOT NULL CHECK (
        as_of_date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'
    )
);

CREATE TABLE retirement_balances (
    id         INTEGER PRIMARY KEY,
    account    TEXT NOT NULL, -- a CPF account or SRS
    amount     TEXT NOT NULL,
    remarks    TEXT,
    as_of_date TEXT NOT NULL CHECK (
        as_of_date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'
    )
);

CREATE TABLE snapshots (
    date                      TEXT PRIMARY KEY CHECK (
        date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'
    ),
    cost                      TEXT NOT NULL,
    value                     TEXT NOT NULL,
    cash                      TEXT NOT NULL,
    unrealised                TEXT NOT NULL,
    realised                  TEXT NOT NULL,
    dividends_collected       TEXT NOT NULL,
    expected_annual_dividends TEXT NOT NULL
);

CREATE TABLE settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

-- What takes back the latest change; the session holds only the token.
CREATE TABLE undo_entries (
    token      TEXT PRIMARY KEY,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    payload    TEXT NOT NULL -- JSON
);

-- Forms already saved, so that sending one twice writes once.
CREATE TABLE form_submissions (
    id         TEXT PRIMARY KEY,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    result_url TEXT NOT NULL
);
