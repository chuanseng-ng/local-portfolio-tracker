# Portfolio tracker

A self-hosted web app for keeping track of an investment portfolio: what you
hold, what it cost, what it is worth and what it has paid. One user, one SQLite
file, no account with anyone and nothing loaded from other sites. It is made to
run on a home NAS and be used from a phone or a computer.

Screenshots are not included.

## Quick start with demo data

You need Python 3.12 or newer and [uv](https://docs.astral.sh/uv/).

```sh
export PORTFOLIO_SECRET_KEY="$(openssl rand -hex 32)"
export PORTFOLIO_ADMIN_USERNAME=admin
export PORTFOLIO_ADMIN_PASSWORD_HASH="$(cd src && uv run python -m setup.config)"
make demo
```

The third line asks for a password twice. Then open <http://127.0.0.1:7171> and
log in. Everything shown is invented; it is kept in `data/demo`, apart from any
data of your own. For your own records, use `make run` (data in `data/`).

## Coming from the spreadsheet

The app reads the old spreadsheet once, from an .xlsx download.

1. In Google Sheets, choose File, Download, Microsoft Excel (.xlsx).
2. In the app, open More, then Import from spreadsheet. Choose the file and
   press "Check this file". Nothing is written yet: you see what would be
   imported, or a list of the rows to put right first.
3. Choose the same file again and press the import button.
4. Read the report. It compares the app's own units, cost, realised gain and
   dividends with the figures the spreadsheet had worked out: for each
   instrument, for each transaction row (running units and cost, each sale's
   gain, each dividend's amount) and for each market's totals. A difference is
   listed with both figures and the first row where they part. An instrument
   the spreadsheet shows no figures for is counted as not compared. The report
   also lists the formulas that show how the spreadsheet converts currencies
   and totals cash; send those to whoever maintains the app.

Some rows are not copied as they stand. They are listed before you confirm,
and on the report:

- Crypto is left out unless you untick "Leave out crypto holdings" before you
  check the file: a Stock Summary row whose `Category` (the sector) is Crypto,
  its transactions, and the Cash Register rows that name it. Unticked, they are
  imported like any other holding. The report says which you chose. Either way,
  you can add crypto instruments by hand.
- A ticker written with a colon before its suffix (`ABCD:L`) is imported with a
  dot (`ABCD.L`), the form the price feed uses. A prefix form such as
  `LON:ABCD` is left as it is.
- A sell of more units than were held sells what was held.
- A `Cumulative Units` figure that does not follow from the one above it (a
  running total typed over) is not used: the Buy, Sell and Split rows are.

After either of the last two, differences in units, cost and realised gain, on
that row, on later ones and in the instrument's and market's figures, are shown
under "Changed on import". Anything else, such as dividends or an earlier row,
counts as a difference.

The file is read and not stored. The limit is 10 MB. Tickers come in unchecked
and are checked on the first price refresh.

To import again (say after correcting the spreadsheet), do the same and, before
you press the import button, tick "Delete everything in the app and import
again". Checking the file needs no tick. Ticking it removes all that the app
holds, including what you entered in it since, after first saving a backup as
`backups/before-import-<date>-<time>.sqlite3` in the data folder.

The `Yrly` tab and the bonus splitting table are not imported.

## Expected yearly dividends

For an instrument with a ticker, each refresh adds up the dividends per unit
that the price feed lists for the last 12 months (trailing 12 months) and uses
that as the yearly figure. Special one-off payments are counted, and an
accumulating fund shows none. If the feed has missed a payment the total is
low; the instrument page says how many payments it counted, so you can check.
A figure you type is used until the feed has a payment dated after the day you
typed it, and whenever the feed shows no payments. A figure from the spreadsheet
has no date, so the feed's payments replace it. To keep your own figure without
changing it, tick "Use my figure instead of the price feed's" when you save.

Things to know:

- A payment whose date shifts by a few days from one year to the next can drop
  out of the 12 months, or be counted twice in them, for a short while.
- Shares quoted in pence are not read unless the feed names the currency of the
  dividend; type the figure yourself.
- A feed figure is dropped once its latest payment is more than a year old. A
  split you record after the feed was last checked divides it, as for prices.
- Real answers from the feed have not been checked from the development
  environment, so look over the figures after your first refresh.

## Expired options

When an option (or anything else) runs out worthless, open its page and press
"Mark as expired". You choose the date, today or earlier and not before its
latest transaction. All units held are closed at no value, so the whole cost
becomes a realised loss; nothing is written in the cash ledger, and its price and
dividends are no longer fetched. It is then hidden from holdings unless closed
ones are shown. Its transactions cannot be changed while it is expired: "Undo
expiry" on the same page puts the units and cost back.

## The cash ledger

Cash is in More, then Cash on a phone, and in the top bar on a wider screen. It
lists every entry in S$, newest first, each with the balance after it (in date
order, whatever order the spreadsheet had them in). The balance may be
overdrawn. Entries can be added, changed and deleted, and a deletion undone.

When you record a Buy, Sell or Div, "Also record in the cash ledger" writes the
matching entry. A foreign trade is converted at the exchange rate shown, which
starts as the latest on file and can be changed to the rate you paid; with none
on file you type one. "Paid with new money" (buys) also records the money put
in. A sale whose fees are more than its proceeds records the difference as money
out. Those entries follow the trade: edit or delete the trade to change them,
and renaming an instrument renames it on them.
Imported entries and ones you add yourself are never changed by a trade, and
imported trades have none of their own.

## Other assets and the summary

Other assets is in More. It holds other holdings (a name, type, currency, cost,
current value, date and remarks) and CPF and SRS balances. A holding's type is
Fund, Private shares, Property, Fixed deposit, Insurance policy, Crypto or
Other, and the page groups them by it. Rows that came from the spreadsheet are
there already, as funds. Entries can be added, changed and deleted, and a
deletion undone. A figure more than 90 days old is tagged as not updated lately,
and still counts. Changing an amount moves the date to today unless you set the
date yourself. A holding in a currency with no exchange rate on file is left out
of the totals on screen, and said so, and no day of history is recorded until
there is a rate. Refreshing prices fetches the rates of these holdings too.

The summary opens with your holdings alone, by market. Once there is cash, an
other holding or a balance, "Everything together" adds them up in S$: holdings,
other holdings and cash make the total, and CPF and SRS make a second total with
it. With holdings of more than one type, each type has its own line. At the
foot, once there are two days of history, a small chart of value against cost
over the year to the latest day links to History.

### Something that is not listed

There are two ways to record it.

- **As a holding with transactions and a typed price.** On the instrument form,
  tick "Not listed on an exchange" and type the price of one unit. You record
  buys, sells and dividends as for a share, so you get units, average cost,
  realised gain and dividends. Its expected yearly dividend is the figure you
  type. It is never asked of the price feed: update the
  price yourself. Suits private shares and bonds that you hold in units. It is
  in the currency of one of the markets.
- **As an other-holdings entry.** Just what it cost and what it is worth, on
  Other assets. No transactions and no dividends. Suits property, a fixed
  deposit or an insurance policy.

Use one or the other for a thing, not both, or it is counted twice.

## Documentation

- [Deployment](docs/deployment.md): Docker, Synology, Tailscale
- [Configuration](docs/configuration.md): every setting
- [Security notes](docs/security-notes.md)
- [Design](docs/superpowers/specs/2027-01-01-portfolio-tracker-web-app-design.md)
  of the whole app, including what is not built yet

## Status

**Exists now**

- Login with lockout, CSRF protection and a strict content policy
- Summary, holdings by market, and a page for each instrument
- Transactions (Buy, Sell, Div, Split): list and filters, add, edit, delete,
  undo of the latest change, and the effect shown before saving
- Average cost, realised and unrealised gain, dividends
- A cash ledger with a running balance, kept by hand and by trades
- Marking a holding as expired, which writes its cost off, and undoing that
- Other holdings by type, CPF and SRS, and totals that include them and the cash
- Adding and editing instruments, with a check of the ticker, or marked as not
  listed and priced by hand
- Prices and exchange rates from Yahoo Finance's unofficial feed, daily and on
  demand; a manual price per instrument. Of the manual price and the feed's, the
  one dated later is used, and the manual one on the same day
- A daily record of the totals (holdings, other holdings and cash) and
  the cash balance (skipped, and said so, while a market or an other holding has
  no exchange rate), and daily backups. Rows the app wrote before it kept other
  holdings counted holdings only, so the history shows a step on the
  upgrade day; rows imported from the spreadsheet counted funds and cash already
- History, in More: value, cost and gain over one month, six months, a year or
  all of it, with dividends by week, month or year and the rows themselves.
  The dividends are your dividend transactions by their dates, foreign ones at
  the latest exchange rate, as on the summary. Read only
- Yearly, in More: dividends and realised gain for each year, as bars and by
  market, foreign amounts at the latest exchange rate. The totals over all years
  are the summary's. Read only
- Light and dark theme, hiding of amounts, phone layout
- A one-time import of the existing spreadsheet, with a reconciliation report
- Export, in More: your holdings, transactions, cash, history, prices and what the
  import changed, as one .xlsx workbook or as CSV files. What is in it and what is
  left out is under [Export](docs/deployment.md#export)
- Demo data, Docker image

An exchange rate cannot be stored by hand: with the feed off, foreign holdings
are left out of the S$ totals unless a rate is already stored (the summary says
so). The rate typed for a trade's cash entry is kept with that entry only. Demo
data comes with invented rates.

## Development

```sh
uv sync --extra dev
make test
make lint
```

The browser tests need Chromium for Playwright
(`uv run playwright install --with-deps chromium`), or set
`PLAYWRIGHT_CHROMIUM_PATH` to one you have.
