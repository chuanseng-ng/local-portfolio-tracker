-- Tickers imported before the importer corrected them: ABCD:L is ABCD.L to the
-- price feed. The rule is the importer's; a prefix such as LON: is left alone.
UPDATE instruments
SET ticker = replace(ticker, ':', '.'), ticker_checked = 0, last_fetch_failed_on = NULL
WHERE instr(ticker, ':') > 1
  -- A ticker that matches is all ASCII, so its characters and bytes are as many.
  -- SQLite's text functions stop at a NUL, and would not see what follows one.
  AND length(ticker) = length(CAST(ticker AS BLOB))
  AND substr(ticker, 1, instr(ticker, ':') - 1) NOT GLOB '*[^A-Z0-9]*'
  AND substr(ticker, 1, instr(ticker, ':') - 1) NOT IN (
      'AMEX', 'AMS', 'ASX', 'BATS', 'EPA', 'ETR', 'FRA', 'HKG', 'LON', 'LSE',
      'NASDAQ', 'NSE', 'NYSE', 'SGX', 'TPE', 'TSE'
  )
  AND length(substr(ticker, instr(ticker, ':') + 1)) BETWEEN 1 AND 3
  AND substr(ticker, instr(ticker, ':') + 1) NOT GLOB '*[^A-Z]*';
