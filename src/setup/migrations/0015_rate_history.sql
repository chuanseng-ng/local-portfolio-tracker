-- Years of past exchange rates the feed has been asked for, so that one it has
-- nothing for is not asked for at every refresh. The rates are in fx_rates.
CREATE TABLE fx_history_asked (
    pair     TEXT NOT NULL,
    year     INTEGER NOT NULL,
    asked_on TEXT NOT NULL CHECK (
        asked_on GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'
    ),
    PRIMARY KEY (pair, year)
);
