-- The one-time import: what was brought in, and what the spreadsheet had
-- worked out, to compare with.

CREATE TABLE import_runs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    imported_at TEXT NOT NULL,
    file_name   TEXT NOT NULL,
    counts      TEXT NOT NULL, -- JSON
    formulas    TEXT NOT NULL DEFAULT '[]' -- JSON
);

CREATE TABLE import_sheet_figures (
    run_id         INTEGER NOT NULL REFERENCES import_runs (id) ON DELETE CASCADE,
    kind           TEXT NOT NULL CHECK (kind IN ('instrument', 'transaction')),
    instrument_id  INTEGER,
    transaction_id INTEGER,
    sheet          TEXT NOT NULL,
    row            INTEGER NOT NULL,
    -- NULL where the spreadsheet had no figure that could be read.
    units          TEXT,
    cost           TEXT,
    realised       TEXT,
    dividends      TEXT
);

CREATE INDEX import_sheet_figures_by_run ON import_sheet_figures (run_id);
