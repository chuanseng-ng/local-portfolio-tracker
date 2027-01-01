# Price Feed Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Prices and exchange rates update once a day and on demand, stale
prices are flagged, instruments can be added and edited in the app with a
ticker check, and the daily job also writes the history snapshot and a backup.

**Architecture:** One small `Feed` interface with a Yahoo implementation
(standard library HTTP only) and a fake for tests and demo mode. A refresh
service reads instruments, asks the feed, and writes `prices` and `fx_rates`.
A background thread in the web process runs the daily job. Routes add a
"Refresh prices" button and instrument add/edit forms.

**Tech Stack:** Python 3.12, Flask, sqlite3, `decimal.Decimal`, `urllib`,
`threading`, pytest, pytest-playwright. No new runtime dependency.

**Spec:** `docs/superpowers/specs/2027-01-01-portfolio-tracker-web-app-design.md`
section 9, and `docs/superpowers/specs/2027-01-01-visual-direction.md` for
every screen.

## Global Constraints

- Money and prices are `Decimal`, stored as TEXT. Parse feed JSON with
  `json.loads(text, parse_float=Decimal)`. No floats anywhere.
- The feed is reached only from the server, only at
  `https://query1.finance.yahoo.com/v8/finance/chart/<symbol>?range=5d&interval=1d`,
  with a 10 second timeout and a generic `User-Agent` (`Mozilla/5.0`). Nothing
  about the owner or the portfolio goes in the request beyond the symbol.
- Tests never touch the network. Every test uses the fake feed; a test that
  would open a socket must fail (block `socket.socket.connect` in a fixture
  for the feed tests).
- A failed fetch never writes a zero or a blank and never deletes a price.
- Manual price still wins over the feed price.
- Demo mode (`PORTFOLIO_DEMO=true`) uses the fake feed and never calls Yahoo.
- New settings: `PORTFOLIO_FEED` (`yahoo` by default; `off` disables all
  fetching, and the buttons then say the feed is switched off) and
  `PORTFOLIO_DAILY_JOB_TIME` (default `00:05`, in `PORTFOLIO_TIMEZONE`).
- Every POST keeps CSRF and the one-time `submission_id`. No inline script or
  `style=`. Copy follows the visual direction's Writing rules.
- Existing guarantees stay tested: 360 px without sideways scroll, 44 px
  targets, labelled inputs, AA contrast, hide-amounts, no console errors.
- Schema changes go in a new migration file `0002_price_feed.sql`; do not
  edit `0001_initial.sql`.
- `uv run pytest -q`, `uv run ruff check .`, `uv run ruff format --check .`
  and `uv run mypy` pass before each commit.

## Review Focus

- Yahoo returns HTTP 404, or HTTP 200 with `chart.error.code` "Not Found",
  for an unknown symbol: that is "unknown ticker", not "feed unreachable".
- Yahoo returns HTTP 429, 401, 5xx, any other `chart.error` (rate limiting
  arrives this way too), a redirect, times out, or returns non-JSON: that is
  "feed unreachable"; nothing is written and the old price stays.
- A quote in a currency other than the one the owner accepted for the ticker
  is never stored. A quote in the accepted currency that differs from the
  market's is converted at the exchange rate before it is stored (the
  owner's decision; see the design, section 9).
- A quote dated more than a day ahead or more than 30 days back is rejected.
- A quote whose `regularMarketPrice` is missing, zero or negative is treated
  as a failed fetch for that instrument.
- London quotes in pence (`currency` `GBp`): never stored as pounds or
  dollars unconverted. Divide by 100 and report the currency as `GBP`.
- Two refreshes at once (button double-tap, or the button during the daily
  job): one runs, the other is told a refresh is already running.
- The daily job thread must not start twice (waitress threads, test app
  factory) and must not run in tests unless a test starts it.
- A price dated today from the feed replaces an earlier feed price of the
  same day (primary key is instrument and date), and never a manual one.

---

### Task 1: Feed interface, Yahoo client and fake

**Files:**
- Create: `src/feed/__init__.py`, `src/feed/base.py`, `src/feed/yahoo.py`,
  `src/feed/fake.py`
- Test: `tests/feed/test_yahoo.py`, `tests/feed/test_fake.py`

**Interfaces (Produces):**

```python
# src/feed/base.py
@dataclass(frozen=True)
class Quote:
    symbol: str
    name: str            # longName, else shortName, else the symbol
    currency: str        # ISO code, upper case; pence already converted
    price: Decimal
    date: dt.date        # regularMarketTime in the exchange's time zone

class UnknownSymbol(Exception): ...
class FeedUnavailable(Exception): ...   # carries a short reason

class Feed(Protocol):
    def quote(self, symbol: str) -> Quote: ...   # raises the two above

def fx_symbol(pair: str) -> str: ...   # 'USD-SGD' -> 'USDSGD=X'
```

`YahooFeed(opener=urllib.request.urlopen, timeout=10)` takes the opener as
an argument so tests pass a stub returning canned bytes. `FakeFeed(quotes,
unavailable=False)` holds a dict of symbol to `Quote`.

- [ ] Tests first, from canned JSON strings in the test file: a normal SGX
  quote; a US quote; an FX quote (`USDSGD=X`); a `GBp` quote converted to
  `GBP` and divided by 100; `chart.error` "Not Found" raises
  `UnknownSymbol`; `result: null` raises `UnknownSymbol`; HTTP 404 raises
  `UnknownSymbol`; HTTP 429, 500, `URLError`, `TimeoutError` and invalid
  JSON raise `FeedUnavailable`; missing, zero or negative price raises
  `FeedUnavailable`; the price is a `Decimal` equal to the JSON text
  (`41.2` stays `Decimal("41.2")`); the symbol is URL-quoted; a symbol with
  characters outside `[A-Za-z0-9.=^-]` or longer than 20 raises
  `UnknownSymbol` without a request.
- [ ] Implement. Commit.

### Task 2: Refresh service, migration, settings

**Files:**
- Create: `src/setup/migrations/0002_price_feed.sql`,
  `src/domain/refresh.py`, `src/repository/feed_state.py`
- Modify: `src/setup/config.py`, `src/main.py`, `src/repository/prices.py`,
  `src/repository/instruments.py`, `docs/configuration.md`
- Test: `tests/domain/test_refresh.py`, `tests/setup/test_config.py`

**Migration:** `instruments` gains `ticker_checked INTEGER NOT NULL DEFAULT 0
CHECK (ticker_checked IN (0, 1))` and `last_fetch_failed_on TEXT` (ISO date,
NULL when the last fetch worked). New table `feed_runs (id INTEGER PRIMARY
KEY AUTOINCREMENT, started_at TEXT NOT NULL, finished_at TEXT, kind TEXT NOT
NULL CHECK (kind IN ('daily', 'manual')), updated INTEGER NOT NULL DEFAULT 0,
failed INTEGER NOT NULL DEFAULT 0)`.

**Interfaces (Produces):**

```python
# src/domain/refresh.py
@dataclass(frozen=True)
class RefreshResult:
    updated: int
    failed: tuple[str, ...]     # instrument names, in name order
    rates_updated: int
    rates_failed: tuple[str, ...]   # pairs
    unavailable: bool           # the feed could not be reached at all

def refresh_prices(conn, feed: Feed, today: dt.date, kind: str) -> RefreshResult
def seconds_until_next_manual(conn, now: dt.datetime) -> int   # 0 when allowed
class RefreshRunning(Exception): ...
```

Rules:
- Instruments considered: not archived, ticker not empty.
- For each: `feed.quote`. On success write `prices` (source `feed`, the
  quote's date, replacing a same-day feed row), clear `last_fetch_failed_on`,
  set `ticker_checked` to 1. On `UnknownSymbol` or `FeedUnavailable` set
  `last_fetch_failed_on` to today and add the name to `failed`.
- Rates: one per market currency other than SGD (`<CCY>-SGD`), via
  `fx_symbol`, written with `set_rate`.
- If the first three requests in a run all raise `FeedUnavailable`, stop,
  mark the rest failed, and set `unavailable`.
- A process-wide `threading.Lock` guards a run; a second caller gets
  `RefreshRunning`. A manual run is refused within 60 seconds of the last
  finished manual run (`feed_runs`).
- `create_app` builds the feed from config (`YahooFeed`, `FakeFeed` in demo
  mode, none when `off`) and stores it in `app.extensions["feed"]`; tests
  pass their own.

- [ ] Tests first for each rule above, plus: manual price untouched; a
  failed instrument keeps its old price row; a `GBP`-market instrument whose
  market currency is USD gets the `USD-SGD` rate only once.
- [ ] Implement. Commit.

### Task 3: Refresh button and stale tags

**Files:**
- Create: `src/routes/refresh_routes.py`
- Modify: `src/routes/portfolio.py`, `src/templates/summary.html`,
  `src/templates/holdings.html`, `src/templates/_macros.html`,
  `src/static/css/app.css`, `src/main.py`
- Test: `tests/routes/test_refresh_routes.py`, `tests/e2e/test_refresh.py`

- `POST /prices/refresh` (login, CSRF, `submission_id`, `next` limited to a
  local path): runs `refresh_prices(kind="manual")`, flashes one sentence,
  redirects back.
- Flash copy, exact:
  - "18 prices updated." (singular "1 price updated.")
  - "16 prices updated. 2 could not be fetched: Name A, Name B." (more than
    five names: first five then "and 3 more")
  - "The price feed could not be reached. Your prices are unchanged."
  - "Prices were refreshed less than a minute ago. Try again in 40 seconds."
  - "A refresh is already running."
  - "The price feed is switched off."
  - "No holdings have a ticker, so there is nothing to refresh."
- Button "Refresh prices": secondary (outline) button on the summary and on
  each holdings page, beside the existing controls; a line in soft ink under
  it, "Prices last refreshed 1 Jan 2027, 00:05." or "Prices have not been
  refreshed yet." Works without JavaScript (a plain form).
- Stale: a holding whose ticker is set, with no manual price, whose
  `last_fetch_failed_on` is not NULL, shows the ochre tag "stale since
  <date of its latest price>" in place of "price from <date>". The summary
  warning becomes "2 prices are stale since 28 Dec 2026." (earliest date;
  singular form too). Instruments without a ticker are never stale.
- Holdings with a ticker and `ticker_checked` 0 show the tag "ticker not
  checked".

- [ ] Tests first: every flash sentence; rate limit; the tags; no-JS post;
  CSRF; a reused `submission_id` does not refresh twice; e2e: tap the
  button at 360 px with the fake feed and see the sentence, no sideways
  scroll, no console errors, contrast of the new tag.
- [ ] Implement, screenshot at 360, 768 and 1280 in both themes, look at
  them, fix. Commit.

### Task 4: Add and edit instruments with the ticker check

**Files:**
- Create: `src/routes/instrument_form.py`,
  `src/templates/instrument_form.html`
- Modify: `src/routes/instrument_routes.py`, `src/templates/instrument.html`,
  `src/templates/holdings.html`, `src/templates/transaction_form.html`,
  `src/repository/instruments.py`
- Test: `tests/routes/test_instrument_form.py`,
  `tests/e2e/test_instrument_form.py`

- `GET/POST /instruments/new?market=<code>` and the existing edit post on
  the instrument page. Fields: name, market, category, sector, ticker
  (optional), manual price (optional), annual dividend per unit (optional).
- Links: "Add instrument" on each holdings page; on the add-transaction
  form, "Not listed? Add an instrument" which returns to the form with the
  new instrument chosen.
- The check is a two-step server flow, so it works without JavaScript:
  1. Posting the form with a new or changed ticker looks it up and shows
     the same form again with a confirmation panel: "D05.SI: DBS Group
     Holdings, SGD, last S$ 41.20." and the button "Save with this ticker".
     Nothing is saved yet.
  2. Posting again with `confirmed_ticker` equal to the ticker saves, sets
     `ticker_checked` to 1 and writes the quote as today's feed price.
  - Unknown: error by the field, "No instrument was found for XYZ. Check
    the symbol and its exchange suffix, such as .SI for Singapore." Nothing
    saved.
  - Currency differs from the market's: the panel adds "This ticker trades
    in USD, but SGD holdings are in SGD." and a required checkbox "Use it
    anyway".
  - Feed unreachable or switched off: the panel says "This ticker could not
    be checked because the price feed could not be reached." and offers
    "Save without checking"; saved with `ticker_checked` 0.
  - Ticker unchanged on edit, or empty: no lookup.
  - Tickers are trimmed and upper-cased; the lookup is keyed on what is
    shown, so changing the ticker between the two steps forces a new check.
- Validation: name required and unique within its market (case-blind,
  message "You already have an instrument called X in SGD."), at most 200
  characters; market must exist; prices and dividend non-negative decimals.

- [ ] Tests first for each branch above, plus: step 2 with a forged
  `confirmed_ticker` that was never looked up still performs the lookup;
  double submit creates one instrument; the transaction form round trip;
  e2e at 360 px for the happy path and the unknown-ticker path.
- [ ] Implement, screenshot, look, fix. Commit.

### Task 5: Daily job, snapshot and backup

**Files:**
- Create: `src/jobs/__init__.py`, `src/jobs/daily.py`, `src/jobs/backup.py`,
  `src/domain/snapshot.py`, `src/repository/snapshots.py`
- Modify: `src/main.py`, `docker/entrypoint.py` only if needed,
  `docs/deployment.md`, `docs/configuration.md`, `docs/security-notes.md`,
  `README.md`
- Test: `tests/jobs/test_daily.py`, `tests/jobs/test_backup.py`,
  `tests/domain/test_snapshot.py`

**Interfaces (Produces):**

```python
def run_daily(conn_factory, feed, config, now: dt.datetime) -> None
def next_run(now: dt.datetime, at: dt.time, zone: ZoneInfo) -> dt.datetime
def start_scheduler(app) -> None      # idempotent; a daemon thread
def write_backup(db_path: Path, backup_dir: Path, today: dt.date, keep: int = 30) -> Path
```

- `run_daily`: `refresh_prices(kind="daily")`, then write the snapshot row
  for the job's run date from the same totals the summary shows (read the
  `snapshots` table's columns in `0001_initial.sql` and fill every column
  the current code can compute; leave the others at their neutral value and
  list them in the report), then `write_backup`. Each step runs even if the
  one before failed; failures are logged, never raised into the thread.
- A day's snapshot is written once (primary key date); a rerun replaces it.
- Missed run: at start, if no daily `feed_runs` row exists for today and
  the time is past the job time, run once. Missed days stay missing.
- `start_scheduler` is called from `app_from_env` only (not `create_app`)
  and never starts in tests. It runs even when `PORTFOLIO_FEED=off`: the
  job then skips the fetch but still snapshots and backs up.
- Backup: `sqlite3` online backup API to
  `<data dir>/backups/portfolio-YYYY-MM-DD.sqlite3`, file mode 0600, keep
  the newest 30 by name, never delete anything that does not match the name
  pattern.
- Docs: the container needs outbound HTTPS to `query1.finance.yahoo.com`;
  the feed is unofficial and may stop working; how to switch it off; where
  backups are and how to restore one; the new settings.

- [ ] Tests first: `next_run` across midnight in a zone without DST and in
  one with DST (`Europe/London`); missed-run rule; each step runs after a
  failure; snapshot equals the summary's totals for a seeded database;
  backup opens as a valid database, rotation keeps 30, foreign files are
  untouched; scheduler idempotence.
- [ ] Implement. Commit.
