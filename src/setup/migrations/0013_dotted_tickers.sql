-- Tickers imported before the importer corrected them: ABCD:L is ABCD.L to the
-- price feed. The rule and both lists are the importer's: only a colon before a
-- known exchange suffix is changed; a prefix such as LON: or a pair is left alone.
UPDATE instruments
SET ticker = replace(ticker, ':', '.'), ticker_checked = 0, last_fetch_failed_on = NULL
WHERE instr(ticker, ':') > 1
  -- A ticker that matches is all ASCII, so its characters and bytes are as many.
  -- SQLite's text functions stop at a NUL, and would not see what follows one.
  AND length(ticker) = length(CAST(ticker AS BLOB))
  AND substr(ticker, 1, instr(ticker, ':') - 1) NOT GLOB '*[^A-Z0-9]*'
  AND substr(ticker, 1, instr(ticker, ':') - 1) NOT IN (
      'AMEX', 'AMS', 'ARCA', 'ASX', 'BATS', 'BIT', 'BKK', 'BME', 'BOM', 'CPH',
      'CRYPTO', 'CURRENCY', 'CVE', 'EBR', 'ELI', 'EPA', 'ETR', 'FOREX', 'FRA', 'HEL',
      'HKG', 'IDX', 'INDEXDJX', 'INDEXNASDAQ', 'INDEXSP', 'ISE', 'JSE', 'KLSE', 'KRX',
      'LON', 'LSE', 'MUTF', 'NASDAQ', 'NSE', 'NYSE', 'NYSEARCA', 'NZE', 'OTC',
      'OTCMKTS', 'SGX', 'SHA', 'SHE', 'STO', 'SWX', 'TPE', 'TSE', 'TSX', 'TSXV', 'VIE'
  )
  AND substr(ticker, instr(ticker, ':') + 1) IN (
      'AS', 'AX', 'BK', 'BO', 'BR', 'CO', 'DE', 'F', 'HE', 'HK', 'IR', 'JK', 'KL',
      'KQ', 'KS', 'L', 'LS', 'MC', 'MI', 'MX', 'NS', 'NZ', 'OL', 'PA', 'SA', 'SI',
      'SS', 'ST', 'SW', 'SZ', 'T', 'TO', 'TW', 'TWO', 'V', 'VI'
  );
