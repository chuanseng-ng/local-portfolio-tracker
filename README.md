# Portfolio tracker

A self-hosted web app that keeps track of one person's investments: what you
hold, what it cost, what it is worth and what it has paid. It runs in a container
on a home NAS and is used from a phone or a computer over Tailscale. There is one
login, one SQLite file, no account with any service, and no page loads anything
from another site. It is for someone who has been doing this in a spreadsheet and
wants the sums done the same way every time.

Figures are totalled in Singapore dollars (S$). Holdings are grouped into markets
you choose: SGD, USD, UK (London-listed funds priced in US dollars) and TWD to
start with.

![Summary page: the total held, how it compares with its cost, and one bar for each market](docs/images/summary.png)

Every name and figure in the screenshots is invented
([how they were made](docs/images/README.md)).

## Contents

- [What it does](#what-it-does)
- [How it fits together](#how-it-fits-together)
- [How the numbers are worked out](#how-the-numbers-are-worked-out)
- [Quick start](#quick-start)
- [Settings](#settings)
- [Backups and upgrades](#backups-and-upgrades)
- [Development](#development)
- [Project layout](#project-layout)
- [Limits and things not verified](#limits-and-things-not-verified)
- [More documentation](#more-documentation)

## What it does

### Summary

The first page says what your holdings are worth and how that compares with what
you paid, market by market. Once there is cash, an other holding or a CPF or SRS
balance, "Everything together" adds them up. Below that are realised gain,
dividends collected, expected yearly dividends and yield on cost, and a small
chart of the last year. Warnings say what is old, missing or left out.

![Lower half of the summary: everything together, realised gain and dividends, and a chart of value against cost](docs/images/summary-together.png)

### Holdings

One page per market: units, average cost, last price, value and unrealised gain,
with a bar drawing cost against value. Holdings can be sorted, and closed ones
shown. Each has its own page with its transactions, its details and the price in
use.

![Holdings page for the SGD market, listing five invented companies with their units, cost, value and gain](docs/images/holdings.png)

### Transactions

Buy, Sell, Div and Split. The form shows the effect on your position before you
save, and the latest change can be undone. The list can be filtered.

![List of transactions, newest first, with dividends, sales and purchases](docs/images/transactions.png)

You cannot sell more than you held on the date chosen: the form says so and will
not save, and the server checks again.

![Add transaction form refusing a sale of 5,000 units when only 400 are held](docs/images/oversell.png)

### Cash

A ledger in S$, each entry with the balance after it. A Buy, Sell or Div can
write its own entry here.

![Cash ledger with money paid in, purchases, dividends and a running balance](docs/images/cash.png)

### History and yearly

History draws value against cost over one month, six months, a year or all of it,
with dividends by week, month or year. The line is built from one row a day,
written by the daily job or imported from the spreadsheet. Point at the chart,
drag across it or use the arrow keys to read a day's value, cost and gain; the
summary's chart does the same. Yearly shows dividends and realised gain for each year, by market.

![History page: a line chart of value above cost over twelve months](docs/images/history.png)

![Yearly page: bars and a table of dividends and realised gain for 2026 and 2025](docs/images/yearly.png)

### Other holdings, CPF and SRS, and unlisted things

Things with no ticker can be recorded in two ways. "Other assets" takes just a
cost and a current value (fund, private shares, property, fixed deposit,
insurance policy, crypto or other), and also holds CPF and SRS balances. Or add
an instrument marked "Not listed on an exchange", record buys and dividends as
for a share, and type its price yourself. Use one or the other, not both.

![Other assets page with holdings grouped by type, each with cost, value and the date it was updated](docs/images/other-assets.png)

![Page of an unlisted fund, valued at a price typed by the owner](docs/images/instrument-unlisted.png)

### Expired options

"Mark as expired" on a holding's page closes all its units at no value on a date
you choose, so the cost becomes a realised loss. It can be undone. See
[the user guide](docs/user-guide.md#mark-an-option-as-expired).

### Import from the spreadsheet

The app reads the old spreadsheet from an .xlsx download. It first shows what
would be imported, or the rows to put right, and writes nothing until you confirm.
Afterwards a report compares its figures with the spreadsheet's. Crypto holdings
are left out unless you untick the box.

![Import check: counts of what would be imported, before anything is written](docs/images/import-check.png)

![Import report saying the app's figures match the spreadsheet's](docs/images/import-report.png)

### Export

Everything you have recorded, as one .xlsx workbook or as CSV files in a .zip.
The .zip can be [restored](docs/user-guide.md#restore-from-an-export): you see
what it holds beside what the app holds, a backup is taken, and everything is
replaced.

![Export page with buttons for a workbook and for CSV files](docs/images/export.png)

### Prices

Prices, exchange rates and dividends come from Yahoo Finance's unofficial
interface, once a day and when you press "Refresh prices" (at most once a
minute). You can type a price for any instrument. The feed can be switched off.

### Dark theme, hidden amounts and phones

The theme follows your device until you press the moon button. "Hide" replaces
every money amount with dots, for looking in public; percentages and units stay.
On a narrow screen the menu moves to the bottom.

![Summary page in the dark theme](docs/images/summary-dark.png)

| Summary | Holdings | Amounts hidden |
| --- | --- | --- |
| ![Summary on a phone](docs/images/phone-summary.png) | ![SGD holdings on a phone](docs/images/phone-holdings.png) | ![Summary on a phone with amounts replaced by dots](docs/images/phone-hidden.png) |

## How it fits together

```mermaid
flowchart TD
  B["Phone or laptop browser"]
  subgraph NAS["NAS: one container"]
    W["waitress + Flask app"]
    J["Daily job (a thread of the app)"]
    D[("portfolio.db (SQLite)")]
    K["backups/ (daily copies)"]
  end
  Y["Yahoo Finance feed"]
  B -->|"Tailscale, port 7171"| W
  W --> D
  J --> D
  J --> K
  W -->|"Refresh prices button"| Y
  J -->|"once a day"| Y
```

Only a ticker or a currency pair is sent to the feed.
The login locks after repeated wrong passwords, forms carry CSRF protection and
pages are served with a strict content security policy.

## How the numbers are worked out

Cost is the **weighted average**. A buy adds units times price, plus fees. A sell
takes out the same share of the cost as of the units; the realised gain is the
proceeds, less fees, less that cost. A split changes units and leaves cost alone.

| Invented example | Units | Cost | Average cost | Realised |
| --- | --- | --- | --- | --- |
| Buy 100 at 10.00, fees 5.00 | 100 | 1,005.00 | 10.05 | 0.00 |
| Buy 50 at 13.00, fees 5.00 | 150 | 1,660.00 | 11.0667 | 0.00 |
| Sell 60 at 14.00, fees 6.00 | 90 | 996.00 | 11.0667 | +170.00 |
| Split 2 for 1 | 180 | 996.00 | 5.5333 | +170.00 |

At a price of 6.00 those 180 units are worth 1,080.00, an unrealised gain of
84.00 (8.43%).

Which price values a holding:

```mermaid
flowchart TD
  A{"Has a typed (manual) price?"}
  A -->|"no"| F{"Has a feed price?"}
  F -->|"yes"| U["Use the feed price"]
  F -->|"no"| N["No price: left out of value and cost"]
  A -->|"yes"| C{"Feed price dated later?"}
  C -->|"yes"| U
  C -->|"no, or same day"| M["Use the typed price"]
```

- **Foreign amounts:** value and cost are converted at the latest stored rate, so
  an exchange rate movement changes them but is not shown as a gain of its own. A
  dividend or a realised gain is converted at the rate of its own day.
- **Something missing** is left out and said so, never counted as zero. A holding
  with no price is left out of value, cost, unrealised gain and expected
  dividends; its realised gain and dividends collected still count. A market with
  no exchange rate is left out of the totals.
- **Expected yearly dividends** are the payments per unit the feed lists for the
  last 12 months, times the units held, or the figure you typed.

The full rules, with more examples, are in
[how it works](docs/how-it-works.md).

## Quick start

### On the NAS, with Docker

From a checkout of this repository (on a Synology, put `sudo` before each
`docker` command):

```sh
docker build -t portfolio-tracker .
docker run --rm -it portfolio-tracker python -m setup.config   # makes the password hash
docker run -d --name portfolio --restart unless-stopped -p 7171:7171 \
  -e PORTFOLIO_ALLOW_REMOTE=true \
  -e PORTFOLIO_ADMIN_USERNAME=admin \
  -e 'PORTFOLIO_ADMIN_PASSWORD_HASH=scrypt:32768:8:1$...' \
  -e PORTFOLIO_SECRET_KEY='a long random string' \
  -v portfolio_data:/app/data \
  portfolio-tracker
```

Open `http://<nas-name>:7171` from a device on your Tailscale network and log in
with that user name and password. Do not forward the port on your router and do
not use Tailscale Funnel: the app is not meant to be on the public internet.

Port 7171 was chosen to stay clear of 5000 and 5001, which the Synology's own web
interface uses, and of 7070, used by another app on the same NAS
(Finance_Track_Web).

Synology's Container Manager, `PUID`/`PGID` and HTTPS are covered in
[deployment](docs/deployment.md).

### Try it with invented data

You need Python 3.12 or newer and [uv](https://docs.astral.sh/uv/).

```sh
export PORTFOLIO_SECRET_KEY="$(openssl rand -hex 32)"
export PORTFOLIO_ADMIN_USERNAME=admin
export PORTFOLIO_ADMIN_PASSWORD_HASH="$(cd src && uv run python -m setup.config)"
make demo
```

The third line asks for a password twice. Then open <http://127.0.0.1:7171>. The
data is kept in `data/demo`, apart from your own, and demo mode never calls
Yahoo. Demo data fills instruments, transactions, prices and rates, some cash
entries, other holdings, an SRS balance and about 13 months of daily history, so
that every page has something to show. It is added only to a database that holds
nothing yet: to get what is new in a demo made earlier, delete `data/demo`. For
your own records use `make run` (data in `data/`).

## Settings

All settings are environment variables, read at start. Details are in
[configuration](docs/configuration.md).

| Variable | Default | What it is |
| --- | --- | --- |
| `PORTFOLIO_ADMIN_USERNAME` | required | Login name |
| `PORTFOLIO_ADMIN_PASSWORD_HASH` | required | Scrypt hash of the password |
| `PORTFOLIO_SECRET_KEY` | required | Signs the session cookie |
| `PORTFOLIO_ALLOW_REMOTE` | `false` | Must be `true` in a container |
| `PORTFOLIO_SECURE_COOKIES` | `false` | `true` only when you use HTTPS |
| `PORTFOLIO_DATA_DIR` | `./data` (image: `/app/data`) | Where the database is |
| `PORTFOLIO_PORT` | `7171` | Only when run without the container image |
| `PORTFOLIO_TIMEZONE` | `Asia/Singapore` | Decides what "today" is |
| `PORTFOLIO_DEMO` | `false` | Fills an empty database with invented data |
| `PORTFOLIO_FEED` | `yahoo` | `yahoo` or `off` |
| `PORTFOLIO_DAILY_JOB_TIME` | `00:05` | When prices, history and backup run |
| `PUID` / `PGID` | `100` / `101` | Container only: owner of `/app/data` |

## Backups and upgrades

The daily job copies the database to `backups/` in the data folder and keeps the
newest 30. They are on the same disk as the original, so copy them elsewhere too.

There are two ways to restore:

- [A database backup](docs/deployment.md#the-daily-job-and-backups): the whole
  database as it was, put back by hand with the app stopped.
- [An export (.zip)](docs/deployment.md#restoring-from-an-export): your records,
  restored from a page in the app. The log of price refreshes and the last undo
  are not in it.

To upgrade: take a copy, pull the new code, build the image again and replace the
container with the same port, folder and settings. Read
[Upgrading](docs/deployment.md#upgrading) first.

## Development

```sh
uv sync --extra dev
make test    # uv run pytest -q
make lint    # ruff check, ruff format --check, mypy
```

The browser tests need Chromium for Playwright
(`uv run playwright install --with-deps chromium`), or set
`PLAYWRIGHT_CHROMIUM_PATH` to one you have. `uv run pytest -q --ignore=tests/e2e`
leaves them out.

CI runs on every push and pull request (`.github/workflows/ci.yml`), as two jobs
side by side. One runs lint, format check, type check and all tests. The other
builds the image, runs it in demo mode and asks it for `/healthz` and `/login`.

## Project layout

| Path | What is there |
| --- | --- |
| `src/main.py` | Builds the Flask app; entry point |
| `src/routes/` | One module per page or form |
| `src/domain/` | The calculations: ledger, pricing, summary, history, yearly |
| `src/repository/` | Reading and writing the database |
| `src/setup/` | Settings, login, security headers, database and migrations |
| `src/feed/` | The Yahoo feed and a stand-in for tests and demo |
| `src/jobs/` | The daily job and backups |
| `src/importer/`, `src/export/` | Spreadsheet import, and export |
| `src/demo/` | The invented portfolio |
| `src/templates/`, `src/static/` | Pages, styles, scripts, vendored assets |
| `docker/` | Container entrypoint |
| `tests/` | Unit tests, and browser tests in `tests/e2e/` |

## Limits and things not verified

- One user. No second login, no sharing.
- The price feed is unofficial. It may change, limit you or stop; prices then stay
  as they were and you can type them in. It does not cover everything, so check
  after the first refresh which holdings still have no price.
- Real answers from the feed, dividends included, have not been checked from the
  development environment. Look over prices and dividend figures after your first
  refresh.
- An exchange rate cannot be typed in. With the feed off, foreign holdings are
  left out of S$ totals unless a rate is already stored. A rate typed for a
  trade's cash entry is kept with that entry only.
- Restoring from an export replaces everything; it never merges. The workbook,
  and a .zip made before restoring was added, cannot be restored.
- Figures far beyond any real portfolio are not guarded against everywhere: two
  stock splits of 100,000,000,000,000,000,000 for one, for example, break the
  Summary page.
- The request for past exchange rates has not been checked against the real feed.
  Where it gives nothing for a day, that dividend or sale is converted at the
  latest rate, and the Yearly and History pages say how many are.
- History is not recalculated. Correcting an old transaction does not change the
  rows already written. Rows written before the app counted other holdings and
  cash are marked "holdings only" and left off the charts, not rebuilt.
- A yearly dividend per unit taken from the spreadsheet has no date, so a split
  you record later does not adjust it; the holding's page says so. Type the
  figure per new unit after the split.
- The project has no release yet, so an upgrade is not promised to carry an older
  database over. Back up first.
- The server accepts a whole request before it knows who sent it; see
  [security notes](docs/security-notes.md).

## More documentation

Start at [docs/README.md](docs/README.md).
