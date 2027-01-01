-- Days whose row of history was not written, because a market had no exchange
-- rate. The rows are removed when a day's row is next written.

CREATE TABLE snapshot_skips (
    date       TEXT PRIMARY KEY CHECK (
        date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'
    ),
    -- The codes of those without a rate, separated by commas.
    currencies TEXT NOT NULL
);
