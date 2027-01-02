-- Yearly dividends from the price feed, and when the owner typed their own.

ALTER TABLE instruments ADD COLUMN
    -- Paid per unit in the 12 months to the last answer, in the market's
    -- currency; NULL when there were no payments.
    feed_dividend TEXT;

ALTER TABLE instruments ADD COLUMN
    -- Of the latest of those payments.
    feed_dividend_date TEXT CHECK (
        feed_dividend_date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'
    );

ALTER TABLE instruments ADD COLUMN
    -- How many payments those were.
    feed_dividend_count INTEGER;

ALTER TABLE instruments ADD COLUMN
    -- When the feed last answered about dividends; NULL if it never has.
    feed_dividend_checked TEXT CHECK (
        feed_dividend_checked GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'
    );

ALTER TABLE instruments ADD COLUMN
    -- 1 while the feed's pence-quoted dividends name no unit, so are not read.
    feed_dividend_unit_unknown INTEGER NOT NULL DEFAULT 0;

ALTER TABLE instruments ADD COLUMN
    -- When the owner typed annual_dividend_per_unit; NULL if not known.
    dividend_date TEXT CHECK (
        dividend_date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'
    );
