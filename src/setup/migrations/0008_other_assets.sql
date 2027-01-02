-- An unlisted fund has a currency (one of the markets') and may have remarks.
-- The rows already here were imported from the spreadsheet, and are in S$.

ALTER TABLE manual_holdings ADD COLUMN currency TEXT NOT NULL DEFAULT 'SGD';
ALTER TABLE manual_holdings ADD COLUMN remarks TEXT;
