# Local Portfolio Tracker: design

Date: 2027-01-01. Status: awaiting owner approval.

Items marked **(call)** are the designer's choices, not things the owner
asked for. The owner can overrule any of them.

## 1. Intent

The owner tracks a personal investment portfolio in a Google Sheet (a
customised copy of the Investment Moats "Stock Portfolio Tracker" template).
They want it replaced by a web app that runs on their Synology NAS and is
reached privately over Tailscale.

Why: the data should live on hardware the owner controls, the sheet's price
lookups are already failing for Singapore stocks, and the owner already runs
a sibling app (Finance_Track_Web) this way and wants the same operating model.

The owner decided: **the app replaces the sheet** as the place data is
entered. The sheet is retired after a one-time import.

## 2. Goals, non-goals, anti-goals

Goals

- Every figure the sheet shows today can be seen in the app, computed from
  the raw transactions.
- On import day, the app's totals match the sheet's.
- Entering a trade or dividend from a phone takes under a minute.
- Prices, FX rates and the daily history snapshot update without the owner
  doing anything.
- Runs as one container on the NAS next to Finance_Track_Web, with no port
  clash.

Non-goals

- More than one user, or roles.
- Broker or bank API sync, or importing broker statements.
- Tax reports.
- Intraday or real-time prices.
- Any public internet exposure (no Tailscale Funnel, no port forward).
- A native mobile app.
- Continued two-way sync with the Google Sheet.

Anti-goals (these make it a failure even if it "works")

- Numbers that silently differ from what the sheet would have shown.
- A price feed outage that blanks or zeroes the portfolio.
- Losing transaction history.
- The owner's real financial data ending up in the git repository.

## 3. What exists today (the sheet)

Thirteen tabs. Only the values were readable during design; the formulas and
the Apps Script were not, so calculation rules below were inferred from the
values and must be proven by the import check in section 7.

| Tab | Role | Size |
| --- | --- | --- |
| Transactions, Transactions USD, Transactions GBP, Transactions TWD | Input. Buy, Sell, Div, Split rows per market | about 140, 290, 70, 0 real rows |
| Cash Register | Input. Hand-kept ledger of money in and out | about 330 rows |
| Stock Summary (one per market) | Derived per holding, plus input columns: category, tickers, manual price, last dividend per unit | 10 to 22 holdings each |
| Portfolio Summary | Derived totals by bucket, plus input: unlisted holdings, CPF balances, SRS, a bonus-splitting note table | 1 screen |
| Portfolio History | One row per day written by a script at midnight | about 2,130 rows from 2021-03-02 |
| Yrly | Derived dividends and realised gains by year, in base currency | 1 row per year |
| Ref | Dropdown lists and FX rates | lists |

The transaction tabs carry template padding rows (blank date, zero values,
sometimes the text "Error"). These are not data.

Base currency is SGD. Markets today: SGD, USD, GBP (London-listed funds
priced in USD), TWD (empty).

## 4. Constraints

- Host: Synology NAS, Docker via Container Manager. The image is built on the
  NAS so the CPU architecture matches. DSM's Docker has no buildx.
- Access: Tailscale only.
- Port: must not be 7070 (Finance_Track_Web) or 5000/5001 (DSM).
  **(call)** Use **7171**, configurable by environment variable.
- The NAS needs outbound internet for the price feed. Everything else works
  without internet.
- The repository is private, but real figures, holdings and the sheet link
  still stay out of it. Test fixtures are synthetic.

## 5. Approaches

Considered for what the app is:

1. **App replaces the sheet** (chosen by the owner). One-time import, then
   all entry happens in the app. Data leaves Google. Costs the most to build
   because the calculations must be re-implemented and proven.
2. Read-only dashboard that keeps syncing from the sheet. Less work, but the
   data stays on Google, the sheet stays link-readable, and the broken
   Singapore prices stay broken.
3. Self-host an existing open-source tracker (for example Ghostfolio).
   Nothing to build, but it would not reproduce this sheet's buckets, CPF
   view or weighted-average figures, and it brings a heavier stack
   (Postgres, Redis) than the NAS pattern the owner already runs.

Considered for how it is built **(call)**: follow Finance_Track_Web's shape
(Python, Flask, server-rendered pages, SQLite, one container) as a
**separate app and repository**. A JavaScript single-page app with an API
was dropped: it doubles the moving parts for a one-user tool. Adding
portfolio pages into Finance_Track_Web itself was dropped: the owner asked
for a separate port, and the two apps share no data.

## 6. Architecture

```
Phone / laptop (Tailscale) ──> NAS :7171 ──> container "portfolio-tracker"
                                              ├─ web app (Flask + waitress)
                                              ├─ daily job (prices, FX, snapshot, backup)
                                              └─ /app/data  (volume)
                                                   ├─ portfolio.db (SQLite)
                                                   └─ backups/
                                     daily job ──> Yahoo Finance (outbound only)
```

- Python 3.12, Flask, Jinja templates, waitress, SQLite. **(call)**
- One process. The daily job runs in-process on a scheduler; no second
  container, no cron on the NAS. **(call)**
- Money, units and prices are exact decimals end to end. No floats. Units
  can be fractional (up to 8 decimal places); prices up to 6.
- Database schema is versioned with migrations from the first release.
- CSS, fonts and chart library are served from the container, not from a
  CDN, so pages work with no internet. **(call)** (The sibling app uses CDNs.)

### Data stored

| Table | Holds |
| --- | --- |
| markets | code (SGD, USD, GBP, TWD, extensible), currency, display order |
| instruments | name, market, category (Dividend, Growth, Cold Storage, Archive, Cash), sector, feed ticker, manual price, annual dividend per unit, archived flag |
| transactions | date, type (Buy, Sell, Div, Split), instrument, units, price per unit, fees, split ratio, remarks |
| cash_entries | date, flow (Inflow, Outflow), sub-flow, amount in base currency, related asset, conversion ratio, remarks, optional link to the transaction that created it |
| manual_holdings | unlisted funds: name, cost, current value, as-of date |
| retirement_balances | CPF accounts (Ordinary, OA-Invest, Special, Medisave, Retirement) and SRS: amount, remarks, as-of date |
| prices | instrument, date, price, source (feed or manual) |
| fx_rates | currency pair, date, rate |
| snapshots | date, cost, value, cash, unrealised, realised, dividends collected, expected annual dividends |
| settings | base currency, job time, feed on/off |

Everything on the summary, holdings and yearly pages is computed from these
on request. Nothing derived is stored except the daily snapshot.

## 7. Calculation rules

Inferred from the sheet's values and confirmed on sample rows:

- **Cost method: weighted average**, per instrument.
- Buy: cost added = units × price + fees.
- Sell: proceeds = units × price − fees. Cost removed = previous cost ÷
  previous units × units sold. Realised gain = proceeds − cost removed.
- Div: amount = units held × dividend per unit. Adds to dividends collected;
  does not change cost.
- Split: units × ratio; total cost unchanged.
- Unrealised gain = units × last price − remaining cost.
- Last price = whichever is dated later, the manual price or the latest
  feed price; on the same date the manual price. (Changed by the owner
  after the first import: a manual price used to win always, which left
  imported manual prices in place however often prices were refreshed.)
- Expected annual dividends = units × annual dividend per unit. The sheet's
  "Last DPU" column is a full-year figure typed by hand (its yields only make
  sense that way). The app labels it "annual dividend per unit", keeps it
  hand-maintained, and never changes it when a Div is recorded. **(call)**
- Foreign markets are shown in their own currency on their holdings page and
  converted to SGD on the summary.

Not yet provable from values alone, so **the builder must match the sheet
rather than guess**. Whatever the sheet does is kept, even where another
method might be more correct **(call)**; changing a method is a later,
separate decision for the owner.

How the builder finds out: the owner supplies the sheet as an .xlsx download,
which contains the cell formulas and the exact layout. It is read in a
scratch folder outside the repository and never committed. Stage 2 starts
with reading it and writing down the three answers below and the tab layouts
(headers and positions only, no figures) in this document. Until the file is
supplied, stage 2 cannot start; stage 1 can.

- Which FX rate converts foreign cost, realised gains and dividends to SGD
  (today's rate for everything, or the rate at transaction time).
- How the yearly page converts foreign amounts.
- How the "Cash Register" bucket on the summary is derived.

**Acceptance check.** The importer produces a reconciliation report. For
every instrument: units, cost, realised gain and dividends collected must
equal the sheet's Stock Summary figure to the cent. Summary bucket totals and
yearly totals must match to the cent when fed the sheet's own prices and FX
rates from the import file. Any mismatch is listed, and unexplained ones go
back to the owner before the sheet is retired.

## 8. One-time import

- The owner downloads the sheet as an .xlsx file from Google and uploads it
  on an import page (admin only). Nothing is fetched from Google by the app.
- Imports: four transaction tabs, Cash Register, instrument details from the
  Stock Summary tabs (category, ticker, manual price, last dividend per
  unit), unlisted holdings, CPF and SRS balances, all Portfolio History rows,
  current FX rates.
- Skips padding rows. Rejects the file with a readable list of problems if a
  real row cannot be parsed; imports nothing in that case.
- Allowed only into an empty database, or after an explicit "wipe and
  re-import" confirmation.
- Ends on the reconciliation report (section 7).
- The bonus-splitting note table on the summary tab is not imported.
  **(call)** It is a planning note, not portfolio data.

## 9. Prices, FX and the daily job

- Source **(call)**: Yahoo Finance through its unofficial interface. It
  covers SGX (`.SI`), US, London (`.L`) and Taiwan (`.TW`) tickers and FX
  pairs, which Google's feed no longer does for SGX. It is unofficial and can
  break.
- Because it can break: a failed fetch keeps the last known price, marks the
  holding "stale since <date>", and shows one banner on the summary. It
  never writes a zero or blank. A manual price is used until the feed has
  a price dated later.
- Instruments with no ticker (bonds, savings bonds, unlisted funds) are
  manual only and are never flagged stale.
- The fetch sits behind one small interface so the source can be swapped.
- Daily job, default 00:05 Asia/Singapore (the sheet snapshots at midnight):
  fetch prices and FX, write the day's snapshot row, take a database backup.
  Daily only: no hourly fetch (the owner's decision).
- "Refresh prices" button on the summary and on each holdings page: runs the
  price and FX fetch on demand for every instrument with a ticker. It does
  not write a snapshot or a backup. It reports the result in a sentence
  ("18 prices updated. 2 could not be fetched: <names>.") and is limited to
  one run a minute so repeated taps cannot get the feed blocked.
- Ticker check (the owner's decision): instruments are added and edited in
  the app, and a ticker is looked up on the feed before it can be saved. The
  form shows what was found ("D05.SI: DBS Group Holdings, SGD, last
  S$ 41.20") and the owner confirms it. A ticker the feed does not know
  cannot be saved. A ticker whose currency differs from the instrument's
  market is shown as a warning the owner must acknowledge; its prices are
  then converted to the market's currency at the latest exchange rate (the
  owner's decision) and the holding is tagged "converted from <currency>".
  A later quote in any currency other than the accepted one is rejected, and
  with no exchange rate from the last 7 days no price is stored. The ticker stays
  optional, since manual-only instruments have none. If the feed cannot be
  reached, the check cannot run: the form says so and offers "Save without
  checking", and the instrument is marked "ticker not checked" until a
  later fetch returns a price for it.
- Snapshot rows must line up with the imported history: each row uses the
  latest price available at job time for every market (as the sheet did) and
  is dated the way the sheet's script dates its rows. The script's dating is
  read from the owner's file or, failing that, from the owner pasting the
  script; the default if neither is available is the job's run date.
  **(call)**
- If the container was off at job time, the job runs at next start and
  writes that day's snapshot only. Missed days stay missing. **(call)**

## 10. Screens and experience

Design priorities, in order: correct numbers that are easy to read on a
phone; fast entry; nothing that needs explaining.

Principles

- **Phone first.** Remote use is a phone on Tailscale. Every page works at
  360 px wide with no sideways scrolling. Desktop gets wider tables, not a
  different app.
- **Say the currency.** The sheet prints "$" for every currency. The app
  labels amounts (S$, US$) and each holdings page states its currency once
  in the header.
- **Gains and losses never rely on colour alone**: sign and arrow as well as
  green/red.
- **Numbers align.** Right-aligned, fixed-width digits, two decimals for
  money, up to four for prices.
- **Hide amounts** toggle in the header masks every money figure (for use in
  public). Percentages stay visible. Remembered per device.
- Light and dark theme, following the device by default.
- Closed positions (zero units) are hidden by default, with a "show closed"
  switch. The sheet has many.
- Installable to the phone home screen.
- Look and feel follows Finance_Track_Web (same component library and
  typography) so the two apps feel like a pair. **(call)**

Navigation: bottom bar on phone, top bar on desktop.
Summary · Holdings · Transactions · Cash · More (History, Yearly, Other
assets, Import/Export, Settings).

Summary (phone sketch, figures invented)

```
┌──────────────────────────────┐
│ Portfolio        [hide] [☾]  │
│ S$ 120,000                   │
│ ▲ S$ 4,100   +3.5% unreal.   │
│ with CPF  S$ 200,000     [v] │
│ ⚠ 2 prices stale since 28 Dec│
├──────────────────────────────┤
│ [ allocation ring by bucket ]│
├──────────────────────────────┤
│ SGD securities   15,000 12%  │
│   ▲ 3,400  +29.3%            │
│ USD securities   20,000 17%  │
│   ▲ 250    +1.3%             │
│ UK securities    64,000 53%  │
│   ▼ 4,200  −6.2%             │
│ Unlisted         21,000 18%  │
├──────────────────────────────┤
│ Realised · Dividends · Yield │
│ [ value vs cost, last 12 mo ]│
└──────────────────────────────┘
        ( + ) add transaction
```

- Summary: headline value, unrealised gain, "with CPF" line that can be
  collapsed, stale-price banner, allocation by bucket, bucket list, then
  realised gains, dividends collected, expected annual dividends and yield,
  and a small value-versus-cost chart linking to History. Tapping a bucket
  opens its holdings.
- Holdings: one tab per market. Cards on phone, sortable table on desktop.
  Each holding shows name, units, average cost, last price (with a "manual"
  or "stale" tag), market value, unrealised gain and percent. Tap for the
  instrument page.
- Instrument page: position figures, realised gain, dividends collected,
  yield on cost, its transactions, and editable details (category, sector,
  ticker, manual price, last dividend per unit).
- Transactions: newest first, filter by market, instrument, type and year.
- Add transaction (the most-used screen): reached from a floating "+" on
  every page. Type chosen with four large buttons (Buy, Sell, Div, Split);
  the form shows only the fields that type needs. Instrument is a
  type-ahead over existing names with "add new" inline. Date defaults to
  today. **Before saving it shows the effect**: new units, new average
  cost, and for a sale the realised gain. Selling more than is held is
  blocked with a plain message. After saving, an "undo" appears for a few
  seconds.
- Editing or deleting an old transaction recomputes everything after it and
  shows the before/after of the position for confirmation.
- Cash: the ledger with running total, and an add form. The owner's ledger
  already records every trade by hand (purchase, sale proceeds, dividend),
  usually with a matching money injection. So on the transaction form a
  checked-by-default box "also record in cash ledger" writes that entry
  **(call)**:
  - Buy → Outflow / Purchase of Asset. Sell → Inflow / Proceeds from Sale.
    Div → Inflow / Dividend Income. Split → nothing.
  - Amount is in SGD: trade amount × a conversion ratio that defaults to the
    latest FX rate and can be overtyped with the rate actually paid.
  - A second box, "paid with new money", also writes the matching Money
    Injection (for a buy) so the running total stays as the owner keeps it
    today. Off by default for sells and dividends.
  - The cash entry is linked to its transaction: editing, deleting or
    undoing the transaction updates or removes it. Cash entries typed
    directly, and all imported ones, are independent and never touched.
  Imported cash rows are kept exactly as they were.
- History: value, cost and gain over time with range buttons (1M, 6M, 1Y,
  All), plus dividends over time. Read-only.
- Yearly: dividends and realised gains per year, per market, as bars and a
  table.
- Other assets: unlisted funds, CPF accounts and SRS, each an amount with an
  "as of" date. The summary shows when these were last updated.
- Import/Export: the one-time import, and export of every table to .xlsx or
  CSV at any time.
- Every list has an empty state that says what to do next. Errors say what
  went wrong and what to do, in plain words.
- Accessibility: keyboard reachable, labelled inputs, contrast at WCAG AA in
  both themes, touch targets at least 44 px.

## 11. Security and operations

Same model as Finance_Track_Web:

- One login (username and password hash supplied by environment variable),
  session cookie, CSRF protection on every form, login attempt lockout,
  security headers with a strict content policy.
- Refuses non-local connections unless explicitly enabled by environment
  variable.
- Container starts as root only to fix ownership of `/app/data`, then drops
  to an unprivileged user (PUID/PGID). Health check endpoint.
- Configuration by environment variables prefixed `PORTFOLIO_`. No secrets
  in the image or repository.
- Synology: build on the NAS, run in Container Manager, port 7171 → 7171,
  volume `/volume1/docker/portfolio/data` → `/app/data`, auto-restart.
- Tailscale: open `http://<nas-name>:7171`. Optional HTTPS through
  `tailscale serve` on its own HTTPS port so it does not take over the one
  Finance_Track_Web may already use. **(call)**
- Backups: a consistent copy of the database is written to
  `/app/data/backups/` daily, keeping the last 30. **(call)** The deployment
  guide tells the owner to include the folder in Hyper Backup.
- Docs shipped: deployment on Synology, remote access, configuration, data
  and backup, and how to retire the sheet.

## 12. Testing

- Calculation rules have unit tests built from small synthetic ledgers
  covering buys, partial and full sells, dividends, splits, fractional
  units, fees, re-buying after a full exit, and edits to old rows.
- Importer tests use a synthetic workbook shaped like the real one,
  including padding rows and "Error" cells.
- Feed tests use recorded responses; no test touches the network.
- Browser tests cover login, add/edit/undo a transaction, the summary, and
  the phone layout at 360 px.
- CI runs lint, type checks and tests on every push.
- The real reconciliation (section 7) is run by the owner on the NAS with
  their real file; its report is the go-live gate.

## 13. How the work is run

The owner set the roles: Fable plans, Opus orchestrates, reviews and acts as
second planner, Sonnet executes. Work is delivered in this order, each stage
usable on its own:

1. Skeleton: login, health check, container, deployment docs, running on
   port 7171.
2. Data model, calculation rules, importer, reconciliation report.
3. Summary, holdings, instrument, transactions and entry flow.
4. Cash, other assets, history, yearly, export.
5. Price feed, daily job, "Refresh prices" button, add and edit instrument
   with the ticker check, stale handling, backups.
6. Polish: accessibility pass, phone install, remaining docs.

## 14. Left to the builder

- Library choices within the stack above (scheduler, chart library, feed
  client, migration tool), provided assets are served locally.
- Exact schema, indexes and how decimals are stored.
- Route names, template structure, and visual details within section 10.
- Caching of computed figures, if pages prove slow.
