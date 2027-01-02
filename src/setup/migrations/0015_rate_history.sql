-- Years of past exchange rates the feed has been asked for, so that one it has
-- nothing for is not asked for at every refresh. The rates are in fx_rates.
CREATE TABLE fx_history_asked (
    pair     TEXT NOT NULL,
    year     INTEGER NOT NULL,
    -- When it last answered; NULL while it never has.
    asked_on TEXT CHECK (
        asked_on GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'
    ),
    -- Set while the last request went unanswered, and higher for a later one,
    -- so that such years take turns.
    failed   INTEGER,
    PRIMARY KEY (pair, year)
);
