# Deployment

The app ships as a Dockerfile; you build the image yourself. It listens on port
**7171** and keeps everything in `/app/data`. It is meant to run beside
Finance_Track_Web, which uses port 7070: the two share nothing. Port 7171 also
stays clear of 5000 and 5001, which the Synology's own web interface uses.

Every setting is described in [configuration.md](configuration.md). The Docker,
Synology and Tailscale steps below have not been run on a NAS by the authors
([what is not verified](limits.md#not-verified)).

## Contents

- [How it fits together](#how-it-fits-together)
- [Docker](#docker)
- [Synology Container Manager](#synology-container-manager)
- [Reaching it over Tailscale](#reaching-it-over-tailscale)
- [Upgrading](#upgrading)
- [The daily job and backups](#the-daily-job-and-backups)
- [Prices from the internet](#prices-from-the-internet)
- [Importing the spreadsheet](#importing-the-spreadsheet)
- [Export](#export)
- [Troubleshooting](#troubleshooting)

## How it fits together

```mermaid
flowchart TD
  B["Phone or laptop browser"]
  subgraph NAS["NAS: one container"]
    W["waitress + Flask app"]
    J["Daily job (a thread of the app)"]
    D[("portfolio.db (SQLite)")]
    K["backups/ (copies)"]
  end
  Y["Yahoo Finance feed"]
  B -->|"Tailscale, port 7171"| W
  W --> D
  W -->|"before a restore or a deleting import"| K
  J --> D
  J -->|"daily copy"| K
  W -->|"Refresh prices button"| Y
  J -->|"once a day"| Y
```

Only a ticker or a currency pair, and for past exchange rates a span of dates, is
sent to the feed. No page loads anything from another site.

## Docker

1. Build, from a checkout of this repository:

   ```sh
   docker build -t portfolio-tracker .
   ```

2. Make the password hash (it asks twice):

   ```sh
   docker run --rm -it portfolio-tracker python -m setup.config
   ```

3. Run:

   ```sh
   docker run -d --name portfolio --restart unless-stopped -p 7171:7171 \
     -e PORTFOLIO_ALLOW_REMOTE=true \
     -e PORTFOLIO_ADMIN_USERNAME=admin \
     -e 'PORTFOLIO_ADMIN_PASSWORD_HASH=scrypt:32768:8:1$...' \
     -e PORTFOLIO_SECRET_KEY='a long random string' \
     -v portfolio_data:/app/data \
     portfolio-tracker
   ```

4. Open <http://localhost:7171>.

Notes:

- `PORTFOLIO_ALLOW_REMOTE=true` is required: without it every request through
  the published port is refused with a 403.
- Single-quote the hash, so that the shell leaves its `$` alone.
- Make the secret key once (`openssl rand -hex 32`) and keep it: a new one logs
  everyone out.
- "Today" is the date in `PORTFOLIO_TIMEZONE` (default `Asia/Singapore`), not
  the container's UTC. Add e.g. `-e PORTFOLIO_TIMEZONE=Europe/London` if you
  live elsewhere.

**Who owns the data.** The container starts as root only long enough to give
`/app/data` to `PUID:PGID` (default `100:101`), then runs the app as that user.
A named volume, as above, needs nothing. For a host folder, set `PUID` and
`PGID` to the ids of its owner (`id <user>` shows them). If you start the
container with `--user`, nothing is changed, so make the folder writable
yourself.

## Synology Container Manager

1. **Make the data folder**, in File Station or over SSH:
   `/volume1/docker/portfolio/data`. Keep it on the NAS's own disks, not on a
   share mounted from elsewhere.
2. **Get the code onto the NAS**, e.g. into `/volume1/docker/portfolio/src`
   (`git clone`, or download the ZIP and unpack it).
3. **Build the image on the NAS**, so that it matches the NAS's processor. Over
   SSH (Control Panel → Terminal & SNMP → Enable SSH), with a DSM
   administrator account:

   ```sh
   cd /volume1/docker/portfolio/src
   sudo docker build -t portfolio-tracker .
   ```

   Docker on Synology needs `sudo`. A warning that the legacy builder is
   deprecated can be ignored.
4. **Make the password hash:**

   ```sh
   sudo docker run --rm -it portfolio-tracker python -m setup.config
   ```

5. **Find your ids** for `PUID` and `PGID`: `id <your DSM user>`, often `1026`
   and `100`.
6. **Create the container** in Container Manager → Container → Create, from the
   image `portfolio-tracker`:
   - **Auto-restart:** on
   - **Port:** local `7171` → container `7171`
   - **Volume:** `/volume1/docker/portfolio/data` → `/app/data`, read/write.
     Mount only this path, never `/app` or `/app/src`.
   - **Environment:**

     | Variable | Value |
     | --- | --- |
     | `PORTFOLIO_ALLOW_REMOTE` | `true` (required) |
     | `PORTFOLIO_ADMIN_USERNAME` | your choice |
     | `PORTFOLIO_ADMIN_PASSWORD_HASH` | the line from step 4, without quotes |
     | `PORTFOLIO_SECRET_KEY` | a long random string (`openssl rand -hex 32`) |
     | `PORTFOLIO_TIMEZONE` | your time zone, if not `Asia/Singapore` |
     | `PUID` | from step 5 |
     | `PGID` | from step 5 |

   - Do **not** choose a user for the container: it must start as root to hand
     over the folder, and drops root by itself.
7. Open `http://<nas-name>:7171` and log in.

To try it with invented data first, make a second container with
`PORTFOLIO_DEMO=true`, another data folder and another local port. Do not turn
it on for the folder that will hold your own records.

If the container keeps restarting, its log (`sudo docker logs --tail 30
<container name>`) names the setting that is missing or wrong.

## Reaching it over Tailscale

With Tailscale running on the NAS and the Tailscale app on in your phone or
laptop, open `http://<nas-name>:7171`. Nothing else is needed. Tailscale
encrypts the connection between your devices.

Do not use Tailscale Funnel, and do not forward port 7171 on your router: both
put the app on the public internet.

**Optional: HTTPS with `tailscale serve`.** Give this app its own HTTPS port, so
that it does not replace a serve that already points at another app. On the NAS:

1. See what is being served now, then add this app:

   ```sh
   sudo tailscale serve status    # what is being served now
   sudo tailscale serve --bg --https=8443 http://127.0.0.1:7171
   ```

2. Open `https://<nas-name>.<your-tailnet>.ts.net:8443` (Tailscale needs HTTPS
   certificates switched on for your tailnet).
3. Set `PORTFOLIO_SECURE_COOKIES=true`, and from then on use the HTTPS address
   only: logging in over plain `http://` no longer works.

Behind `serve`, all your devices reach the app from one address, so they share one
login-lockout counter: five wrong passwords from any of them locks all of them out
for 15 minutes. Restarting the container clears it.

## Upgrading

1. Take a copy of the database of this very moment (the app also backs itself up
   once a day, see [below](#the-daily-job-and-backups)):

   ```sh
   sudo docker exec <container name> python -c "import sqlite3; s=sqlite3.connect('/app/data/portfolio.db'); d=sqlite3.connect('/app/data/portfolio-backup.db'); s.backup(d)"
   ```

2. Update the code.
3. Run `sudo docker build -t portfolio-tracker .` again.
4. Replace the container with one that has the same port, folder and environment.
   Database changes the new version needs are applied when it starts.
5. Press "Refresh prices" and look over the figures.

What you may see change after an upgrade from a version without ticker repair,
"holdings only" marks or dated exchange rates:

- Tickers such as `ABCD:L` now read `ABCD.L` and are priced at the next refresh.
- Older history rows may be tagged "holdings only" and leave the charts, and
  History may say that one row's scope is not known.
- Dividends collected and realised gains in S$ change, change again as past rates
  arrive, and then settle.
- The Summary and History pages are bigger, since they now carry each day of the
  chart so that it can be read off.
- A `.zip` downloaded before restoring was added cannot be restored: download a
  new export.

The details:

- **No release yet.** Until the first release, the database layout may change
  without an upgrade step: after updating such a version, an older database may
  not work.
- **Markets.** The upgrade that added the [Markets page](user-guide.md#markets)
  gives the four markets the names they already showed and changes nothing else.
  A restore now replaces your markets with those of the export; one made before
  this upgrade brings back the four the app started with.
- **History rows marked "holdings only".** Daily rows written by the app before
  it kept other holdings, CPF and SRS counted your holdings only; later rows also
  count other holdings and cash. At the first start after the upgrade the app
  marks the earlier rows, if there is any cash entry or other holding. History
  lists them with the tag "holdings only" and leaves them off its chart, its
  change figure and the summary's chart, so that the line does not step up on the
  upgrade day (where every row is marked, they are drawn). Their figures are not
  changed. Rows imported from the spreadsheet already counted all three and are
  not marked.
  - Which rows they are is worked out from when the database was upgraded, in
    `PORTFOLIO_TIMEZONE` and against `PORTFOLIO_DAILY_JOB_TIME`. The upgrade day's
    row, if it has one, can be marked although it counted all three: if the app
    was stopped and first started again after the job time, or if the old version
    skipped the day for want of an exchange rate and the new one wrote it later.
  - A row of the day of an import made before the upgrade is marked only where its
    figures show it: all of them nothing, or a cost below its cash. A row of
    nothing from before that day, after rows that held something, is marked too.
    Otherwise the app cannot tell whether the spreadsheet or the app wrote the
    import day's row, so it is not marked, and History says that it may count
    holdings only.
  - If the times of the upgrade or of the import cannot be read from the database,
    nothing is marked and the log says so; earlier rows may then count holdings
    only.
- **Unlisted instruments.** The upgrade that added the "Not listed on an exchange"
  mark set it on every instrument that had no ticker; untick it where that is
  wrong.
- **Dividend figures.** After your first refresh, look over the expected yearly
  dividends. The feed's payments replace figures that have no date, such as those
  from the spreadsheet, and real answers from the feed have not been checked from
  the development environment. See
  [how they are worked out](how-it-works.md#expected-yearly-dividends).
- **Dated exchange rates.** Realised gains and dividends are now converted at
  each day's exchange rate, so past S$ figures change. Those for dates the app
  already has a rate for change at the upgrade; the others change again as past
  rates arrive over the next refreshes. Once a year's rates are on file, its
  figures stay put. An entry dated today can still move until that day's final
  rate is stored. For the past rates, a refresh now asks the feed for a year of a
  currency pair at a time, after the prices and within the same 60 seconds, so
  the first refreshes can take longer than usual; what one has no time for is
  asked for by the next. That request has not been checked against the real
  feed: if it gets nothing usable, those entries stay at the latest rate, and the
  Yearly and History pages say how many. Value and cost do not change. In the
  [export](#export), the history's realised and dividends columns are on the new
  basis from the first row written after the upgrade; earlier rows are unchanged.
- **Tickers.** Imported tickers are unchecked until the first price refresh. A
  ticker written with a colon before its exchange suffix (`ABCD:L`) is changed to
  a dot on import, and listed as a change. Tickers imported earlier in that form
  are corrected on upgrade, with nothing to wipe or import again; the next refresh
  prices them. The colon is changed only when what follows it is one of these
  suffixes: `AS AX BK BO BR CO DE F HE HK IR JK KL KQ KS L LS MC MI MX NS NZ OL PA
  SA SI SS ST SW SZ T TO TW TWO V VI`, and what precedes it is not the name of an
  exchange. Every other ticker with a colon is left as it is, such as `LSE:ABCD`,
  `NYSEARCA:ABCD` or `BTC:USD`. To correct one, open the instrument, choose "Edit
  details", type the ticker the price feed uses (`ABCD.L` for London, `ABCD.SI`
  for Singapore, no suffix for the US, a hyphen for a crypto or currency pair such
  as `BTC-USD`) and save.

## The daily job and backups

Each day at `PORTFOLIO_DAILY_JOB_TIME` (default `00:05`) the app fetches prices,
records the day's totals and backs up the database. A day counts as done once
its totals are recorded: if the app was off, or stopped part-way, it finishes the
day when it next starts that day, without fetching a second time. Days it was off
stay missing. With the feed off it still records and backs up. The job follows
the clock as it is, so putting the clock right does not stall it.

A day's cost and value are those of your holdings, other holdings and
cash together, as the spreadsheet's history rows have them. CPF and SRS are not
part of them.

If a market you hold, or the currency of an other holding, has no exchange rate
at all, the day's totals are not recorded, since they would leave that part out.
The summary says so until a later day is recorded, and the day is tried again
like any day not recorded; the backup is still made.

Backups are `backups/portfolio-YYYY-MM-DD.sqlite3` inside the data folder, e.g.
`/volume1/docker/portfolio/data/backups/`. The newest 30 are kept; files with
other names are never deleted. They are on the same disk as the database, so
copy them elsewhere (e.g. with Hyper Backup) to survive losing it.

A backup is one of two ways back; the other is
[restoring from an export](#restoring-from-an-export). A backup holds the whole
database, the log of price refreshes and the last undo included.

**To restore one:**

1. Stop the container.
2. In the data folder, move `portfolio.db` and, if they are there,
   `portfolio.db-wal` and `portfolio.db-shm` somewhere else. A log left behind
   would be applied to the restored file and damage it.
3. Copy the backup into the data folder and rename the copy `portfolio.db`. It
   must be readable and writable by `PUID`.
4. Start the container.

## Prices from the internet

The app works without internet access, except for fetching prices. For that the
container needs outbound HTTPS to `query1.finance.yahoo.com`, and to nowhere
else. Only the ticker or currency pair is sent, and, for past exchange rates,
the first and last day of the span wanted: a year and the week before it, up to
yesterday at the latest.

The feed is Yahoo Finance's unofficial interface: it may change, limit you or
stop working. Prices then stay as they were, marked stale, and you can type a
price by hand. To fetch nothing at all, set `PORTFOLIO_FEED=off`.

A price typed by hand (a manual price) is dated the day you save it, or, when
imported, the day the spreadsheet gives. It is used until the feed has a price
dated later; on the same day the manual one is used. The instrument's page says
which is in use.

A ticker quoted in another currency than its market's can be accepted when you
add it. Its prices are then converted at the latest exchange rate, and the
holding says so. With no rate from the last 7 days, no price is stored.

Changing or removing an instrument's ticker removes the prices the feed gave for
it, so it shows "no price" until the new ticker supplies one. Manual prices stay.

An instrument marked "Not listed on an exchange" has no ticker and is never
asked of the feed: its price is the one you type.

## Importing the spreadsheet

The steps are in the [user guide](user-guide.md#import-the-spreadsheet). Make
sure the container is not the demo one: demo data counts as data, and would
have to be deleted by the import.

The copy taken before an import deletes the data is
`backups/before-import-YYYYMMDD-HHMMSS.sqlite3` in the data folder. These are
never removed or replaced by the app, unlike the daily backups; delete them
yourself when you no longer want them. Restore one as you would
[a daily backup](#the-daily-job-and-backups).

The image's command gives waitress `--inbuf-overflow=12582912`, so that an
uploaded workbook is held in memory rather than written to a temporary file. If
you replace the command, keep that option. A proxy in front of the app must
allow uploads of 10 MB. The same holds for restoring an export.

## Export

More, then Export, downloads your data as one workbook (`.xlsx`) or as CSV
files in a `.zip`: instruments, transactions, cash entries, other holdings, CPF
and SRS balances, the daily history, the days the daily job skipped, stored
prices and exchange rates, the list of markets, and everything the import changed
or left out. It is a copy to keep, made when you ask; the app does not keep it.
The `.zip` also holds `restore.json`, the same records exactly as stored, and
can be [restored](#restoring-from-an-export). The workbook cannot, because a
spreadsheet rounds long figures.

- In the daily history, the realised gain and dividends collected of a row are
  those worked out when it was written. Rows written from the upgrade to dated
  exchange rates on convert each at its own day's rate; earlier rows are
  unchanged.
- The file holds real figures, whatever "Hide" is set to, and nothing protects
  it once it is downloaded. Keep it as you would a bank statement.
- To open the data in a spreadsheet, use the workbook. Every amount, quantity,
  price and rate in it is a number. A spreadsheet keeps 15 significant digits,
  so a longer figure is rounded to 15, half up (away from zero). In a note or
  other text, a carriage return becomes a line feed.
- The CSV files are for other programs, and hold every figure as stored. Opened
  directly in a spreadsheet program, they can change values, such as a ticker's
  leading zeros. In them an empty text looks the same as a missing one.
- In the CSV files, text that a spreadsheet could read as a formula has an
  apostrophe in front. This does not cover a spreadsheet program set to split
  CSV files at each semicolon: what follows a semicolon inside a text can still
  be read as a formula there.
- Left out: the records that undo a change and the list of sent forms
  (short-lived workings of the app), the logs of the price feed, each import's
  counts, formulas and copy of the old spreadsheet's figures (the import report
  shows them, and `restore.json` holds them), settings (the app's notes about this
  database), and the login name, password and keys, which are not in the
  database.
- One export or restore is made at a time. A second one waits a few seconds,
  then says that another is still running; try it again in a moment. With
  scripts on, the export page's buttons rest for about 10 seconds after a press.

### Restoring from an export

More, then Export, then "Restore from an export"; the steps are in the
[user guide](user-guide.md#restore-from-an-export).

- Only `restore.json` is read. It is loaded first into a scratch database in
  memory, at the version of the app that made it, upgraded by the app's own
  migrations and checked, down to figures the app would never write, such as a
  negative price or an exchange rate of nothing. A file from a newer version of
  the app is refused: upgrade first.
- A `.zip` downloaded before restoring was added has no `restore.json` and
  cannot be restored.
- The copy taken first is `backups/before-restore-YYYYMMDD-HHMMSS.sqlite3` in
  the data folder, kept like the copies taken before an import: the app never
  removes it.
- Everything is replaced in one transaction and then compared row by row with
  the file. On any failure the database stays as it was.
- The `.zip` may be at most 10 MB, with at most 64 MB of `restore.json` and
  128 MB in all inside.
- A check is good for an hour, in the login that made it.
- A page opened before a restore, or before an import that deletes first, saves
  nothing afterwards: open it again.
- Where History could not vouch for one day's row in the database exported, it
  says the same after the restore. A file that does not record this leaves the
  day of the latest import in doubt.
- It waits for no price refresh: while one runs, it asks you to try again. A
  daily job that comes due during a restore waits for it, up to two minutes.
- The history is what the export holds. If it has no row for today, there is
  none until the daily job next runs or the app is restarted.
- The exchange rates in the export come back as they were. The record of which
  past years the feed was asked about is not in it, so the next refresh asks
  again. That adds rates only for days that have none, so a figure moves only if
  the export lacked the rate of its day.
- The id of a deleted transaction is not used again afterwards.
- Configuration (login, time zone, port) is not in an export; set it up as
  usual.

## Troubleshooting

**"This page is not available from this device"** (a 403). The app is answering
only the computer it runs on. To open it from elsewhere, set
`PORTFOLIO_ALLOW_REMOTE=true` and restart the app, or recreate the container. A
container needs this even for the computer it runs on, because a request through
a published port comes from outside the container.

Each refused request writes one warning to the app's log (`docker logs
<container name>`): "Refused a request from another device." followed by the
setting to change.
