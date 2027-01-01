# Portfolio Tracker Initial Version Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A runnable, demo-able first version: login, database, calculation
engine, and the summary, holdings, instrument and transaction screens with
the add/edit/undo flow, on synthetic demo data, in a container on port 7171.

**Architecture:** One Flask app (server-rendered Jinja pages) over SQLite,
served by waitress. Calculations are pure functions over lists of
transactions in `src/domain/`; repositories do SQL only; routes glue the two.
Nothing derived is stored.

**Tech Stack:** Python 3.12, Flask, Flask-WTF (CSRF), waitress, stdlib
`sqlite3` and `decimal`, Bootstrap 5.3 + Chart.js + Inter/Space Grotesk fonts
vendored under `src/static/vendor/`, pytest, pytest-playwright, ruff, mypy
(strict), uv for locking.

**Spec:** `docs/superpowers/specs/2027-01-01-portfolio-tracker-web-app-design.md`
(spec stages 1, the calculation part of 2, and 3). Sibling app for patterns
to copy, read-only: `/home/user/chuanseng-ng/finance_track_web`.

**Out of this plan (later plans):** importer and reconciliation (needs the
owner's .xlsx), cash ledger, other assets, history, yearly, export, price
feed, daily job, backups, Tailscale docs.

## Global Constraints

- Port **7171**, overridable by `PORTFOLIO_PORT`. Never 7070, 5000, 5001.
- All config by environment variables prefixed `PORTFOLIO_`:
  `PORTFOLIO_ADMIN_USERNAME`, `PORTFOLIO_ADMIN_PASSWORD_HASH` (werkzeug
  scrypt), `PORTFOLIO_SECRET_KEY`, `PORTFOLIO_ALLOW_REMOTE` (default false),
  `PORTFOLIO_SECURE_COOKIES` (default false), `PORTFOLIO_DATA_DIR` (default
  `./data`; `/app/data` in the image), `PORTFOLIO_DEMO` (default false).
- Database file: `<data dir>/portfolio.db`.
- Money, units and prices are `decimal.Decimal` everywhere. No `float` in
  `src/`. Stored in SQLite as TEXT. Units up to 8 decimal places, prices up
  to 6. Internal values are never rounded; rounding (ROUND_HALF_UP) happens
  only when formatting for display: money 2 dp, prices up to 4 dp.
- Base currency SGD. Markets seeded: SGD (S$), USD (US$), GBP (US$ — London
  funds priced in USD), TWD (NT$).
- No CDN: every asset is served from `src/static/`. Content-Security-Policy
  allows `'self'` plus per-request nonces only.
- No real financial data, holdings or the sheet link in the repository. All
  fixtures and demo data are invented.
- Every state-changing request is POST with CSRF. Every page except
  `/login`, `/healthz` and static files requires login.
- Pages work at 360 px wide with no horizontal scroll. Touch targets at
  least 44 px. Gains/losses show sign and arrow (▲ ▼), not colour alone.
- Currency is always labelled (S$, US$); never a bare "$".
- `ruff check`, `ruff format --check`, `mypy` (strict) and `pytest` pass at
  every commit. Commit messages carry no model identifiers beyond the
  attribution trailer given by the orchestrator.

## Review Focus

1. Editing or deleting an old transaction so that a later sale exceeds the
   units held: the change is refused with a plain message; nothing is saved.
   (Task 3 test `test_validate_rejects_history_that_oversells`, Task 6 test
   `test_edit_that_breaks_later_sale_is_refused`.)
2. An instrument with units but no price at all (no manual price, no feed
   price): shown as "no price", excluded from value totals, and the summary
   says how many holdings are unpriced. Never counted as zero value.
   (Task 3 `test_position_without_price_has_no_value`, Task 5
   `test_summary_flags_unpriced_holdings`.)
3. Bad form input: blank, non-numeric, negative or zero units/price, more
   decimals than allowed, a date in the future, a split ratio of 0. The form
   comes back with the typed values kept and a message per field; no 500.
   (Task 6 `test_add_rejects_bad_input` parametrized.)
4. Empty database (first run, no demo): every page renders with an empty
   state and a next step, no division by zero in percentages.
   (Task 5 `test_pages_render_with_empty_database`.)
5. Fully sold then re-bought instrument: average cost restarts from the new
   purchase; realised gain and dividends from before are kept.
   (Task 3 `test_rebuy_after_full_exit_restarts_average_cost`.)

## Amendments (these override the task text below)

- Task 5's `test_pages_render_with_empty_database` covers only `/` and
  `/holdings/SGD`; the `/transactions` case moves to Task 6.
- Bootstrap's CSS embeds `data:` SVG icons, which the CSP blocks. Task 1
  overrides those rules in `app.css` with local SVG files under
  `src/static/icons/ui/`. The CSP is not loosened.
- `demo.seed.seed(conn, today: date | None = None)`: feed-price dates are
  relative to `today` (default: the current date); tests pass a fixed date.
- Chart data is passed to the page as strings, keeping `float` out of `src/`.
- Task 8: the docs state that the container needs
  `PORTFOLIO_ALLOW_REMOTE=true` to be reachable through its published port,
  and CI installs its own Chromium (`playwright install --with-deps
  chromium`); the "do not install" rule applies only to the build machine.
- `PORTFOLIO_PORT` applies when running `python src/main.py` directly; the
  container image always listens on 7171 inside the container, and the host
  port is chosen by the port mapping.

---

## File Structure

```
pyproject.toml  uv.lock  Makefile  Dockerfile  .dockerignore  .gitignore
README.md  docker/entrypoint.py  .github/workflows/ci.yml
docs/deployment.md  docs/configuration.md
src/main.py                    create_app(), waitress entry point
src/setup/config.py            Config dataclass from env; hash-password CLI
src/setup/auth.py              login_required, credential check, lockout
src/setup/security_headers.py  CSP nonce + headers
src/setup/db.py                connection per request, migrations runner
src/setup/migrations/0001_initial.sql
src/setup/money.py             parse/format Decimal, currency labels
src/domain/ledger.py           pure position maths
src/domain/summary.py          pure bucket totals
src/repository/{markets,instruments,transactions,prices}.py
src/routes/{auth,health,summary,holdings,instrument,transaction}_routes.py
src/demo/seed.py               invented data, used when PORTFOLIO_DEMO=true
src/templates/*.html           base, login, summary, holdings, instrument,
                               transactions, transaction_form, _macros
src/static/css/app.css  src/static/js/{theme,hide_amounts,txn_form,charts}.js
src/static/vendor/...          bootstrap, chart.js, fonts
src/static/site.webmanifest  src/static/icons/
tests/{setup,domain,repository,routes,e2e}/
```

---

### Task 1: App skeleton, config, login, health check

**Files:** Create `pyproject.toml`, `.gitignore`, `Makefile`, `src/main.py`,
`src/setup/config.py`, `src/setup/auth.py`, `src/setup/security_headers.py`,
`src/routes/auth_routes.py`, `src/routes/health_routes.py`,
`src/templates/base.html`, `src/templates/login.html`,
`src/templates/_macros.html`, `src/static/css/app.css`,
`src/static/js/theme.js`, `src/static/vendor/**`, `tests/conftest.py`,
`tests/setup/test_config.py`, `tests/routes/test_auth_routes.py`,
`tests/routes/test_health_routes.py`.

**Interfaces — Produces:**
- `setup.config.Config` (frozen dataclass): `admin_username: str`,
  `admin_password_hash: str`, `secret_key: str`, `allow_remote: bool`,
  `secure_cookies: bool`, `data_dir: Path`, `port: int`, `demo: bool`;
  `Config.from_env(env: Mapping[str, str]) -> Config` raises
  `ConfigError` naming the missing variable.
- `main.create_app(config: Config) -> Flask`.
- `setup.auth.login_required` decorator; session key `"user"`.
- `tests/conftest.py` fixtures: `config(tmp_path)`, `app`, `client`,
  `auth_client` (already logged in; CSRF disabled in tests via
  `WTF_CSRF_ENABLED=False` except in the CSRF test).
- `base.html` blocks: `title`, `content`, `scripts`; bottom nav on phone /
  top nav on desktop with items Summary, Holdings, Transactions, More;
  header buttons `#hide-amounts-toggle`, `#theme-toggle`; a floating
  `a#add-transaction` on every logged-in page.

- [ ] **Step 1:** Write `pyproject.toml` (deps from Tech Stack; dev extras;
  ruff line-length 88, target py312; mypy strict, `mypy_path = "src"`;
  pytest `pythonpath = ["src"]`), `.gitignore` (must include `data/`,
  `*.db`, `.env`, `*.xlsx`, `*.csv`), `Makefile` targets `run`, `test`,
  `lint`, `demo`. Run `uv lock`.
- [ ] **Step 2:** Vendor assets with `npm pack` from registry.npmjs.org:
  `bootstrap@5.3` (`dist/css/bootstrap.min.css`,
  `dist/js/bootstrap.bundle.min.js`), `chart.js@4` (`dist/chart.umd.js`),
  `@fontsource/inter` and `@fontsource/space-grotesk` (latin woff2, weights
  400/500/600 and 500/600/700). Copy only those files plus each licence.
- [ ] **Step 3:** Write failing tests:

```python
def test_from_env_requires_secret_key():
    with pytest.raises(ConfigError, match="PORTFOLIO_SECRET_KEY"):
        Config.from_env({"PORTFOLIO_ADMIN_USERNAME": "a",
                         "PORTFOLIO_ADMIN_PASSWORD_HASH": "x"})
def test_port_defaults_to_7171(env): assert Config.from_env(env).port == 7171
def test_healthz_is_public(client):
    r = client.get("/healthz"); assert r.status_code == 200 and r.json == {"status": "ok"}
def test_pages_redirect_to_login(client):
    assert client.get("/").headers["Location"].startswith("/login")
def test_login_success_and_logout(client): ...   # 302 to "/", then POST /logout -> /login
def test_login_wrong_password_shows_error(client): ...  # 200, "Wrong username or password"
def test_lockout_after_5_failures(client): ...  # 6th attempt: 429, "Too many attempts"
def test_post_without_csrf_is_rejected(csrf_app): ...  # 400
def test_remote_address_refused_unless_allowed(app): ...  # REMOTE_ADDR 10.0.0.5 -> 403; allowed when allow_remote
def test_csp_has_no_external_hosts(auth_client): ...  # header has "default-src 'self'" and no "http"
def test_base_template_links_only_local_assets(auth_client): ...  # no "//cdn" or "fonts.googleapis" in body
```

- [ ] **Step 4:** Run `pytest -q`; expect failures (modules missing).
- [ ] **Step 5:** Implement. Lockout: 5 failures per client address within
  15 minutes, in memory. Cookies: HttpOnly, SameSite=Lax, Secure when
  `secure_cookies`. `python -m setup.config` prompts for a password and
  prints its scrypt hash. Theme: `data-bs-theme` from `localStorage`
  `theme`, defaulting to the device's `prefers-color-scheme`.
- [ ] **Step 6:** `pytest -q && ruff check . && ruff format --check . && mypy` all pass.
- [ ] **Step 7:** Commit `Add app skeleton with login and health check`.

### Task 2: Database and schema

**Files:** Create `src/setup/db.py`, `src/setup/migrations/0001_initial.sql`,
`tests/setup/test_db.py`. Modify `src/main.py` (open/close per request, run
migrations at start).

**Interfaces — Produces:**
- `setup.db.connect(path: Path) -> sqlite3.Connection` (row factory
  `sqlite3.Row`, `PRAGMA foreign_keys=ON`, `journal_mode=WAL`).
- `setup.db.migrate(conn) -> int` applies unapplied `NNNN_*.sql` in order
  inside a transaction, records them in `schema_migrations`, returns the
  count applied.
- `setup.db.get_db() -> sqlite3.Connection` (Flask `g`).
- Tables and columns (all amounts TEXT decimals; dates TEXT `YYYY-MM-DD`):
  - `markets(code PK, currency, symbol, sort_order)` seeded with the four
    rows in Global Constraints.
  - `instruments(id PK, name UNIQUE per market, market_code FK, category
    CHECK in ('Dividend','Growth','Cold Storage','Archive','Cash'), sector,
    ticker, manual_price, annual_dividend_per_unit, archived INTEGER)`.
  - `transactions(id PK, date, type CHECK in ('Buy','Sell','Div','Split'),
    instrument_id FK, units, price, fees, split_ratio, remarks, created_at)`.
  - `prices(instrument_id FK, date, price, source CHECK in
    ('feed','manual'), PRIMARY KEY(instrument_id, date))`.
  - `fx_rates(pair, date, rate, PRIMARY KEY(pair, date))` — pair like
    `USD-SGD`.
  - `cash_entries`, `manual_holdings`, `retirement_balances`, `snapshots`,
    `settings` with the columns in spec section 6 (created now, unused in
    this plan).

- [ ] **Step 1:** Failing tests: `test_migrate_creates_all_tables` (the ten
  table names plus `schema_migrations`), `test_migrate_is_idempotent`
  (second call returns 0), `test_markets_seeded` (codes
  `["SGD","USD","GBP","TWD"]` in sort order),
  `test_foreign_keys_enforced` (transaction with unknown instrument raises
  `sqlite3.IntegrityError`), `test_type_check_rejects_unknown_type`.
- [ ] **Step 2:** Run; expect FAIL. **Step 3:** Implement. **Step 4:** All
  checks pass. **Step 5:** Commit `Add SQLite schema and migrations`.

### Task 3: Calculation engine

**Files:** Create `src/setup/money.py`, `src/domain/ledger.py`,
`src/domain/summary.py`, `tests/setup/test_money.py`,
`tests/domain/test_ledger.py`, `tests/domain/test_summary.py`.

**Interfaces — Produces:**

```python
# domain/ledger.py
@dataclass(frozen=True)
class Txn: id: int | None; date: date; type: Literal["Buy","Sell","Div","Split"]
           units: Decimal; price: Decimal; fees: Decimal; split_ratio: Decimal | None
@dataclass(frozen=True)
class Position: units: Decimal; cost: Decimal; realised: Decimal; dividends: Decimal
    # property avg_cost -> Decimal | None  (None when units == 0)
@dataclass(frozen=True)
class Valuation: position: Position; last_price: Decimal | None; price_source: Literal["manual","feed"] | None
    market_value: Decimal | None; unrealised: Decimal | None; unrealised_pct: Decimal | None
    expected_annual_dividends: Decimal; yield_on_cost: Decimal | None
class LedgerError(ValueError): txn_index: int; message: str
def compute_position(txns: Sequence[Txn]) -> Position   # sorts by (date, id); raises LedgerError
def apply(position: Position, txn: Txn) -> Position      # one step; used for the form preview
def value(position, manual_price, feed_price, annual_dividend_per_unit) -> Valuation
# domain/summary.py
@dataclass(frozen=True)
class Bucket: label: str; market_code: str; cost: Decimal; value: Decimal; unrealised: Decimal
    realised: Decimal; dividends: Decimal; expected_annual_dividends: Decimal; unpriced_count: int
def bucket_for_market(label, market_code, valuations: Sequence[Valuation], rate_to_base: Decimal) -> Bucket
def totals(buckets: Sequence[Bucket]) -> Bucket   # label "Total"
# setup/money.py
def parse_decimal(text: str, *, max_dp: int, allow_zero: bool = False) -> Decimal  # raises ValueError with a user-facing message
def fmt_money(amount: Decimal, symbol: str) -> str   # "S$ 1,234.50", "−S$ 13.75"
def fmt_price(price: Decimal) -> str                 # 2 to 4 dp
def fmt_units(units: Decimal) -> str                 # trims trailing zeros, max 8 dp
def fmt_pct(ratio: Decimal | None) -> str            # "+3.44%", "−6.13%", "–" for None
```

Rules (spec section 7): Buy adds `units*price + fees` to cost. Sell:
proceeds `units*price - fees`; cost removed `cost / units_held * units`;
realised += proceeds − cost removed. Div: dividends += `units*price`
(`units` is the count held, `price` the per-unit payout); cost unchanged.
Split: units × `split_ratio`; cost unchanged. Last price = manual if set,
else feed. Foreign conversion to base uses one latest rate for every figure
in the bucket — **provisional**, to be confirmed against the owner's sheet
in the importer plan; keep it in `bucket_for_market` only.

- [ ] **Step 1:** Failing tests (exact values):

```python
def test_buy_adds_fees_to_cost():
    p = compute_position([buy("2024-01-02", "1000", "0.715", fees="30")])
    assert (p.units, p.cost) == (D("1000"), D("745.000"))
def test_partial_sell_uses_weighted_average():
    p = Position(D("4000"), D("11634.99"), D("0"), D("0"))
    p = apply(p, sell("2024-06-01", "1000", "2.923", fees="28"))
    assert p.units == D("3000")
    assert p.cost.quantize(D("0.01")) == D("8726.24")
    assert p.realised.quantize(D("0.01")) == D("-13.75")      # 2895.00 - 2908.7475
def test_dividend_does_not_change_cost(): ...     # 7 units x 0.26 -> dividends 1.82, cost same
def test_split_multiplies_units_keeps_cost(): ... # 2 units cost 1071, ratio 4 -> 8 units, cost 1071
def test_fractional_units(): ...                  # 13.9951 units survive exactly
def test_sell_more_than_held_raises(): ...        # LedgerError, message "Cannot sell 5 units: only 3 held on 2024-03-01"
def test_validate_rejects_history_that_oversells(): ...  # removing an early buy makes a later sell invalid
def test_rebuy_after_full_exit_restarts_average_cost(): ... # avg_cost == new price (+fees), realised kept
def test_same_day_orders_by_id(): ...
def test_position_without_price_has_no_value():
    v = value(Position(D("10"), D("100"), D("0"), D("0")), None, None, None)
    assert v.market_value is None and v.unrealised is None and v.price_source is None
def test_manual_price_wins_over_feed(): ...
def test_unrealised_pct_none_when_cost_zero(): ...
def test_bucket_converts_with_rate(): ...         # USD value 100, rate 1.30 -> 130.00 ; unpriced_count counted
def test_totals_sum_buckets(): ...
def test_fmt_money_negative_and_grouping(): assert fmt_money(D("-1234.5"), "S$") == "−S$ 1,234.50"
def test_parse_decimal_messages(): ...  # "" -> "Enter a number", "abc" -> "Enter a number",
                                        # "-1" -> "Must be more than 0", "1.123456789" (max_dp=8) -> "At most 8 decimal places"
```

- [ ] **Step 2:** Run; FAIL. **Step 3:** Implement. **Step 4:** All checks
  pass; `grep -rnw "float" src/ --include=*.py` prints nothing. **Step 5:**
  Commit `Add ledger calculation engine`.

### Task 4: Repositories and demo data

**Files:** Create `src/repository/{markets,instruments,transactions,prices}.py`,
`src/demo/seed.py`, `tests/repository/test_*.py`, `tests/demo/test_seed.py`.
Modify `src/main.py` (seed when `config.demo` and the database has no
instruments).

**Interfaces — Produces:**
- `markets.list_markets(conn) -> list[Market]` (`code, currency, symbol`).
- `instruments`: `Instrument` dataclass mirroring the table;
  `list_by_market(conn, market_code, include_archived=False)`,
  `get(conn, id) -> Instrument | None`, `find_by_name(conn, market_code, name)`,
  `create(conn, *, name, market_code, category, sector=None, ticker=None) -> int`,
  `update_details(conn, id, *, category, sector, ticker, manual_price, annual_dividend_per_unit)`,
  `search(conn, query, market_code=None, limit=10) -> list[Instrument]`.
- `transactions`: `list_for_instrument(conn, instrument_id) -> list[Txn]`,
  `list_filtered(conn, *, market_code=None, instrument_id=None, type=None, year=None, limit=50, offset=0) -> list[TxnRow]`
  (`TxnRow` = Txn fields + `instrument_name`, `market_code`, `remarks`),
  `get(conn, id)`, `insert(conn, instrument_id, txn, remarks) -> int`,
  `update(conn, id, txn, remarks)`, `delete(conn, id) -> TxnRow` (returns
  the deleted row so undo can re-insert it), `years(conn) -> list[int]`.
- `prices`: `latest_feed_price(conn, instrument_id) -> tuple[Decimal, date] | None`,
  `set_price(conn, instrument_id, date, price, source)`,
  `latest_rate(conn, pair) -> Decimal | None`, `set_rate(conn, pair, date, rate)`.
- `demo.seed.seed(conn) -> None`: invented portfolio — 6 SGD, 6 USD, 4 GBP
  instruments with made-up names ("Harbourfront REIT", "Orchid Bank",
  "Northwind Tech", ...), about 120 transactions over 2022–2026 covering
  every type, one split, two fully closed positions, one instrument with a
  manual price only, one with no price at all, FX rates USD-SGD 1.30 and
  GBP-SGD 1.30 (GBP market is USD-priced), feed prices dated within the last
  3 days except one dated 10 days ago. Deterministic (fixed
  `random.Random(7)`).

- [ ] **Step 1:** Failing tests: round-trip of Decimal text
  (`"13.9951"` in, `Decimal("13.9951")` out), filters, `delete` returns the
  row, `search` is case-insensitive substring, seed produces ≥16
  instruments and a ledger where `compute_position` never raises, seed is
  skipped when instruments exist.
- [ ] **Steps 2–5:** Run/implement/verify/commit `Add repositories and demo data`.

### Task 5: Summary, holdings and instrument pages

**Files:** Create `src/routes/{summary,holdings,instrument}_routes.py`,
`src/templates/{summary,holdings,instrument}.html`,
`src/static/js/{hide_amounts,charts}.js`, `tests/routes/test_summary_routes.py`,
`tests/routes/test_holdings_routes.py`, `tests/routes/test_instrument_routes.py`.
Modify `src/static/css/app.css`, `src/templates/_macros.html`.

**Interfaces — Consumes:** Tasks 3–4. **Produces:** routes `GET /`
(summary), `GET /holdings/<market_code>?closed=1&sort=<field>`,
`GET /instruments/<id>`, `POST /instruments/<id>` (edit details); macros
`money(amount, symbol)` (wraps the figure in `<span class="amount">`),
`gain(amount, pct, symbol)` (arrow + sign + class `gain`/`loss`),
`price_tag(source, stale)`.

Behaviour: spec section 10 Summary/Holdings/Instrument bullets. Stale =
latest feed price older than 4 days and no manual price. Summary shows a
banner "N prices stale since <oldest date>" and, when any, "N holdings have
no price and are left out of totals". Allocation ring (Chart.js doughnut)
by bucket, with the same data in the bucket list. Holdings: cards under
768 px, table above; closed positions hidden unless `closed=1`. Hide
amounts: `localStorage` `hideAmounts`; toggles class `amounts-hidden` on
`<html>`, CSS masks `.amount` as "•••"; percentages stay. The "with CPF"
line and the value-vs-cost chart are omitted in this plan (their data comes
later).

- [ ] **Step 1:** Failing tests: `test_summary_shows_bucket_totals` (small
  fixture with hand-computed S$ totals), `test_summary_flags_unpriced_holdings`,
  `test_summary_stale_banner`, `test_pages_render_with_empty_database`
  (parametrized over `/`, `/holdings/SGD`, `/transactions`; 200 and the
  text "No transactions yet"), `test_holdings_hides_closed_by_default`,
  `test_holdings_labels_currency` (USD page contains "US$" and no amount
  written with a bare "$"), `test_unknown_market_is_404`,
  `test_instrument_page_shows_position_and_transactions`,
  `test_edit_instrument_details_saves_manual_price`,
  `test_gain_markup_has_arrow_and_sign`.
- [ ] **Steps 2–5:** Run/implement/verify/commit `Add summary, holdings and instrument pages`.

### Task 6: Transactions list and entry flow

**Files:** Create `src/routes/transaction_routes.py`,
`src/templates/{transactions,transaction_form}.html`,
`src/static/js/txn_form.js`, `tests/routes/test_transaction_routes.py`.

**Interfaces — Produces:** `GET /transactions` (filters `market`,
`instrument`, `type`, `year`, `page`), `GET /transactions/new?instrument=<id>`,
`POST /transactions/new`, `GET|POST /transactions/<id>/edit`,
`POST /transactions/<id>/delete`, `POST /transactions/undo`,
`GET /api/instruments?q=&market=` (JSON `[{id,name,market_code,units}]`),
`POST /api/transactions/preview` (JSON in: form fields; out:
`{ok, errors:{field:msg}, before:{units,avg_cost}, after:{units,avg_cost}, realised}`
all pre-formatted strings).

Behaviour: spec section 10 "Add transaction" and edit bullets. Type picked
by four radio buttons styled as large buttons; fields per type: Buy/Sell —
units, price, fees; Div — units held (pre-filled from the position on that
date), payout per unit; Split — ratio. Instrument type-ahead uses the API;
"Add new" reveals name, market, category inline and creates the instrument
in the same POST. Date defaults to today (browser), future dates refused
with "Date cannot be in the future". Every save and delete re-validates the
instrument's whole history with `compute_position`; on `LedgerError` nothing
is written and the message is shown. After add/edit/delete the redirect
carries a flash with an Undo button; undo data (the previous row or the new
id) lives in the session for one use.

- [ ] **Step 1:** Failing tests: `test_add_buy_updates_position`,
  `test_add_with_new_instrument_creates_both`,
  `test_add_rejects_bad_input` (parametrized: blank units, "abc", "-1",
  "0", 9 decimal places, future date, split ratio "0" → 200, field message,
  typed values preserved, no row written),
  `test_sell_more_than_held_is_refused`,
  `test_edit_that_breaks_later_sale_is_refused`,
  `test_delete_then_undo_restores_row`, `test_add_then_undo_removes_row`,
  `test_preview_returns_before_and_after` (buy 100 @ 2.00 fee 0 on a
  position of 100 units cost 100 → after avg cost "1.50"),
  `test_preview_reports_realised_for_sell`, `test_list_filters_by_year_and_type`,
  `test_instrument_search_api`.
- [ ] **Steps 2–5:** Run/implement/verify/commit `Add transactions list and entry flow`.

### Task 7: Phone layout, accessibility and browser tests

**Files:** Create `tests/e2e/conftest.py` (live server on a free port with
demo seed), `tests/e2e/test_flows.py`, `tests/e2e/test_layout.py`,
`src/static/site.webmanifest`, `src/static/icons/*`. Modify templates/CSS as
the tests require.

- [ ] **Step 1:** Failing Playwright tests (Chromium at
  `/opt/pw-browsers/chromium` if the default launch fails; run with
  `--tracing off`): `test_login_add_buy_and_undo`;
  `test_preview_appears_before_save`; `test_hide_amounts_masks_money_and_persists`
  (reload keeps it); `test_theme_toggle_persists`;
  `test_no_horizontal_scroll_at_360` (parametrized over `/`,
  `/holdings/USD`, `/transactions`, `/transactions/new`, an instrument
  page: `document.documentElement.scrollWidth <= 360`);
  `test_touch_targets_at_least_44px` (nav items, "+", form buttons);
  `test_every_input_has_a_label`; `test_no_console_errors_or_csp_violations`.
- [ ] **Steps 2–5:** Run/implement/verify/commit `Add phone layout and browser tests`.

### Task 8: Container, CI and deployment docs

**Files:** Create `Dockerfile`, `.dockerignore`, `docker/entrypoint.py`,
`.github/workflows/ci.yml`, `README.md`, `docs/deployment.md`,
`docs/configuration.md`, `tests/test_packaging.py`.

Follow the sibling app's `Dockerfile`, `docker/entrypoint.py` and
`docs/deployment.md` structure: two-stage build from `uv.lock`, entrypoint
chowns `/app/data` to `PUID:PGID` then drops privileges, `EXPOSE 7171`,
`HEALTHCHECK` on `http://127.0.0.1:7171/healthz`, waitress on
`0.0.0.0:7171`. `docs/deployment.md` covers Docker run and the Synology
Container Manager steps with port 7171 → 7171 and volume
`/volume1/docker/portfolio/data` → `/app/data`, and states it runs beside
Finance_Track_Web on 7070. CI: ruff, mypy, pytest (unit + e2e) on push and
pull request, Python 3.12.

- [ ] **Step 1:** Failing tests: `test_dockerfile_uses_port_7171_only`
  (contains "7171"; "7070" appears nowhere in `Dockerfile` or
  `docker/entrypoint.py`), `test_dockerignore_excludes_data_and_env`,
  `test_repo_never_links_the_sheet` (no "docs.google.com/spreadsheets"
  in any tracked file except this test).
- [ ] **Step 2:** Implement. If Docker is available, `docker build` and
  `curl /healthz`; if not, say so in the task report — do not claim the
  image was built.
- [ ] **Step 3:** All checks pass. Commit `Add container, CI and deployment docs`.

---

## Demo hand-off (orchestrator, after Task 8)

Run with `PORTFOLIO_DEMO=true` locally, capture screenshots with Playwright
at 390×844 and 1280×800, light and dark: login, summary, holdings (USD),
instrument, transactions, add-transaction with preview showing. Save under
the session scratchpad, not the repository. No pull request until the owner
has seen the demo.
