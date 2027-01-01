-- The currency of a ticker's quotes. A quote in that currency is stored,
-- converted first where it is not the market's; any other is refused.

ALTER TABLE instruments ADD COLUMN
    -- What was accepted for this ticker: by the owner at the ticker check, or
    -- else the first answer in the market's currency.
    ticker_currency TEXT;
