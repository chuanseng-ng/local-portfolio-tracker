-- The currency of a ticker's quotes. A price is stored only when that is the
-- market's currency, whatever these say.

ALTER TABLE instruments ADD COLUMN
    -- What was accepted for this ticker: by the owner at the ticker check, or
    -- else the first answer in the market's currency. A quote in a currency
    -- other than this one counts as a failed fetch.
    ticker_currency TEXT;

ALTER TABLE instruments ADD COLUMN
    -- The latest quote was not in the market's currency.
    currency_differs INTEGER NOT NULL DEFAULT 0 CHECK (currency_differs IN (0, 1));
