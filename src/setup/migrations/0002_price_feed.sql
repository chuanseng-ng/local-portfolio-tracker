-- The price feed: what is known about each ticker, and the runs that fetched.

ALTER TABLE instruments ADD COLUMN
    -- The feed has answered for this ticker, or the owner has confirmed it.
    ticker_checked INTEGER NOT NULL DEFAULT 0 CHECK (ticker_checked IN (0, 1));

ALTER TABLE instruments ADD COLUMN
    -- NULL while the last fetch worked.
    last_fetch_failed_on TEXT CHECK (
        last_fetch_failed_on GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'
    );

-- Times are ISO 8601 in UTC.
CREATE TABLE feed_runs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at  TEXT NOT NULL,
    finished_at TEXT,
    kind        TEXT NOT NULL CHECK (kind IN ('daily', 'manual')),
    updated     INTEGER NOT NULL DEFAULT 0,
    failed      INTEGER NOT NULL DEFAULT 0
);
