# User guide

## Contents

- [What the pages show](#what-the-pages-show)
- [Find your way around](#find-your-way-around)
- [Read a day off the charts](#read-a-day-off-the-charts)
- [Add a buy](#add-a-buy)
- [Sell](#sell)
- [Record a dividend](#record-a-dividend)
- [Record a split](#record-a-split)
- [Correct or undo a transaction](#correct-or-undo-a-transaction)
- [Mark an option as expired](#mark-an-option-as-expired)
- [Keep the cash ledger](#keep-the-cash-ledger)
- [Add something that is not listed](#add-something-that-is-not-listed)
- [Refresh or type a price](#refresh-or-type-a-price)
- [Markets](#markets)
- [Set the expected yearly dividend](#set-the-expected-yearly-dividend)
- [Import the spreadsheet](#import-the-spreadsheet)
- [Export your data](#export-your-data)
- [Restore from a backup](#restore-from-a-backup)
- [Restore from an export](#restore-from-an-export)

## What the pages show

Every name and figure in the pictures is invented
([how they were made](images/README.md)). Totals are in Singapore dollars (S$).
Holdings are grouped into markets. The app starts with four: SGD, USD, UK
(London-listed funds priced in US dollars) and TWD. You can add, hide or remove
markets on the Markets page.

### Summary

The first page says what your holdings are worth and how that compares with what
you paid, market by market. Once there is cash, an other holding or a CPF or SRS
balance, "Everything together" adds them up. Below that are realised gain,
dividends collected, expected yearly dividends and yield on cost, and a small
chart of the last year. Warnings say what is old, missing or left out.

![Lower half of the summary: everything together, realised gain and dividends, and a chart of value against cost](images/summary-together.png)

### Holdings

One page per market: units, average cost, last price, value and unrealised gain,
with a bar drawing cost against value. Holdings can be sorted, and closed ones
shown. Each has its own page with its transactions, its details and the price in
use.

![Holdings page for the SGD market, listing five invented companies with their units, cost, value and gain](images/holdings.png)

### Transactions

Buy, Sell, Div and Split. The form shows the effect on your position before you
save, and the latest change can be undone. The list can be filtered. A sale of
more units than were held on the date chosen is refused, by the form and by the
server.

![List of transactions, newest first, with dividends, sales and purchases](images/transactions.png)

### Cash

A ledger in S$, each entry with the balance after it. A Buy, Sell or Div can
write its own entry here.

![Cash ledger with money paid in, purchases, dividends and a running balance](images/cash.png)

### History and Yearly

History draws value against cost over one month, six months, a year or all of it,
with dividends by week, month or year. The line is built from one row a day,
written by the daily job or imported from the spreadsheet. Yearly shows
dividends and realised gain for each year, by market.

![History page: a line chart of value above cost over twelve months](images/history.png)

![Yearly page: bars and a table of dividends and realised gain for 2026 and 2025](images/yearly.png)

### Other assets and unlisted things

"Other assets" records things as a cost and a current value (fund, private
shares, property, fixed deposit, insurance policy, crypto or other), and holds
CPF and SRS balances. An instrument marked "Not listed on an exchange" records
buys and dividends as for a share, with a price you type
([which to use](#add-something-that-is-not-listed)).

![Other assets page with holdings grouped by type, each with cost, value and the date it was updated](images/other-assets.png)

![Page of an unlisted fund, valued at a price typed by the owner](images/instrument-unlisted.png)

### Import, export and restore

The [import](#import-the-spreadsheet) reads the old spreadsheet from an .xlsx
download and writes nothing until you confirm. The [export](#export-your-data)
holds everything you have recorded, as one workbook or as CSV files in a .zip,
and the .zip can be [restored](#restore-from-an-export).

![Export page with buttons for a workbook and for CSV files](images/export.png)

### Prices

Prices, exchange rates and dividends come from Yahoo Finance's unofficial
interface, once a day and when you press "Refresh prices" (at most once a
minute). You can type a price for any instrument. The feed can be switched off.

### Dark theme, hidden amounts and phones

The theme follows your device until you press the moon button. "Hide" replaces
every money amount with dots, for looking in public; percentages and units stay.
On a narrow screen the menu moves to the bottom.

![Summary page in the dark theme](images/summary-dark.png)

| Summary | Holdings | Amounts hidden |
| --- | --- | --- |
| ![Summary on a phone](images/phone-summary.png) | ![SGD holdings on a phone](images/phone-holdings.png) | ![Summary on a phone with amounts replaced by dots](images/phone-hidden.png) |

## Find your way around

On a wide screen the top bar has Summary, Holdings, Transactions, Cash and More.
On a phone the bottom bar has Summary, Holdings, Add, Transactions and More, and
Cash is the first item in More. More also holds History, Yearly, Other assets,
Markets, Import from spreadsheet, Export and Log out. "Hide" masks amounts and the moon
button switches the theme; both are remembered on that device.

## Read a day off the charts

On History and on the summary's chart, point at the chart or drag across it to
see the date, value, cost and gain or loss of the day nearest that place. From
the keyboard, reach the chart with Tab, move with Left, Right, Home and End, and
press Escape to clear. The summary's chart is also a link: a click or tap on it
opens History, while a drag only reads.

Every day that has a row can be read, on the summary and in any range of History
that holds up to 800 rows, which is more than two years. A longer range is drawn
from at most 800 of them; a line under the chart then says so, the table lists
every row, and a shorter range reads every day of it.

## Add a buy

1. Press "Add transaction" (on a phone, "Add").
2. Choose Buy, then the instrument. If it is new, add it from the same form:
   name, market and category.
3. Enter the date, units, price per unit and fees, in the market's currency.
4. To have the money recorded too, tick "Also record in the cash ledger". For a
   foreign market check the exchange rate. "Paid with new money" also records the
   money put in.
5. Look at "Effect on your position", then press "Save buy".

## Sell

Choose Sell. "Sell all" fills in every unit held on that date. The form shows the
realised gain before you save, and will not save more units than were held.

![Add transaction form refusing a sale of more units than are held](images/oversell.png)

## Record a dividend

Choose Div. "Units held" is the number the payment was made on, and "Payout per
unit" is the amount each one paid. A dividend adds to "Dividends collected" and
does not change units or cost.

## Record a split

Choose Split and enter the ratio as "new units" for every so many "old units": a
two-for-one split is 2 for every 1. Units change, cost does not. A price dated
before the split is divided by the ratio until a newer one arrives, and so is a
yearly dividend per unit that you typed before it.

## Correct or undo a transaction

Open it from Transactions or from the instrument's page, change it and save, or
delete it. The latest change can be undone from the message that appears after
it. Cash entries written by a trade follow the trade: edit the trade, not the
entry.

## Mark an option as expired

Use this for an option, or anything else, that ran out worthless.

1. Open the holding's page and press "Mark as expired".
2. Choose the date: today or earlier, and not before its latest transaction.
3. Check the figures and press "Mark as expired".

All units held are closed at no value, so the whole cost becomes a realised loss.
Nothing is written in the cash ledger, and its price and dividends are no longer
fetched. It is hidden from holdings unless closed ones are shown, and its
transactions cannot be changed while it is expired. "Undo expiry" on the same
page puts the units and cost back.

## Keep the cash ledger

Cash lists every entry in S$, newest first, with the balance after each. The
balance may be overdrawn. Press "Add a cash entry" for money paid in or taken
out, interest and so on. Entries can be changed and deleted, and a deletion
undone. Entries you add yourself, and imported ones, are never changed by a
trade; imported trades have none of their own.

When a trade writes an entry, a foreign amount is converted at the rate shown,
which starts as the latest on file; change it to the rate you paid. With none on
file you type one. A sale whose fees exceed its proceeds records the difference
as money out. Renaming an instrument renames it on those entries.

## Add something that is not listed

Use one of these for a thing, not both, or it is counted twice.

**With transactions** (private shares or bonds held in units): add an instrument,
tick "Not listed on an exchange" and type the price of one unit. Record buys,
sells and dividends as for a share. It is never asked of the feed, so update the
price yourself. It is in the currency of one of the markets, and its expected
yearly dividend is the figure you type.

**As a value only** (property, a fixed deposit, an insurance policy): More, then
Other assets, then "Add a holding". Give a name, type, currency, cost, current
value and date. There are no transactions and no dividends.

Other assets also holds CPF and SRS balances. A figure more than 90 days old is
tagged as not updated lately, and still counts. Changing an amount moves the date
to today unless you set it yourself. A holding in a currency with no exchange
rate is left out of the totals, and no day of history is recorded until there is
one; refreshing prices fetches these rates too.

## Refresh or type a price

Press "Refresh prices" on the summary or a holdings page. It can be pressed once
a minute. Holdings that fail are named, and their old prices are kept and marked.
A feed price more than 4 days old is marked too.

To type a price, open the holding, open "Edit details" and enter a manual price.
It is used until the feed has a price dated later
([how a price is chosen](how-it-works.md#which-price-is-used)). A new instrument's
ticker is checked when you add it; imported tickers are checked on the first
refresh. Changing or removing a ticker removes the prices the feed gave for the
old one.

A refresh also fetches the exchange rates of past days that a foreign dividend
or sale needs. Where an entry has no rate of its day or the week before, Yearly
and History convert it at the latest rate and say how many there are, and Yearly
marks the year "latest rate used".
See [foreign amounts](how-it-works.md#foreign-amounts).

## Markets

More, then Markets, lists your markets in order, with each one's name, currency,
symbol and how much is recorded in it. The app starts with SGD, USD, UK (priced
in US dollars) and TWD.

**Add a market.** Press "Add a market", give a name of up to 12 characters (shown
on tabs and rows, such as HKD or Hong Kong) and its three-letter currency code.
The symbol may be left empty for the usual one, such as HK$ for HKD. Your own may
be up to 4 characters, without digits, commas or + and −, and with no point at
either end. Two markets may share a currency. Then add instruments to it as usual; for a ticker, use the
price feed's form, such as `0005.HK`.

The exchange rate of a new currency is fetched by the first "Refresh prices" after
something is recorded in the market. Until then its holdings are left out of the
totals and the summary says so, and a buy recorded in the cash ledger asks you to
type the rate.

**Change one.** "Edit" changes the name and the symbol at any time. The currency
can be changed only while nothing is recorded in the market; a usual symbol goes
with it, one of your own stays. "Move up" and "Move down" set the order of the
Holdings tabs and of the summary's rows.

Any change on this page also means that a form left open elsewhere saves nothing:
open that page again. Changing a currency, like removing a market, drops the
"Undo" of your latest change.

**Hide one.** A hidden market leaves the Holdings tabs and the forms that add
instruments and transactions. What is recorded in it still counts in the summary
(where its row is tagged "hidden"), Yearly, History, exports and restores, so no
figure changes. A market in which you still hold something cannot be hidden:
record the sale, or mark an expired option as expired, first. If correcting or
deleting an old entry leaves you holding something in a hidden market, the summary
counts and shows it. To add a late entry, such as a dividend, press "Show", or
start from the instrument's own page.

**Remove one.** Only a market with no instruments, archived and expired ones
included, can be removed. Where other holdings are kept in its currency, it also
stays unless another market has that currency. Removing a market also drops the
"Undo" of your latest change.

SGD is what everything is counted in: it can be renamed and moved, but not
hidden, removed or given another currency.

## Set the expected yearly dividend

For an instrument with a ticker, each refresh takes the dividends per unit the
feed lists for the last 12 months. The holding's page says how many payments that
was. You can type your own figure under "Edit details"; it is used until the feed
has a payment dated after the day you typed it. To go on using yours without
changing it, tick "Use my figure instead of the price feed's" when you save; it
holds until the feed has a payment dated after that day.

After a split, the box still holds the figure as you typed it, and the page says
what it counts for now. Ticking "Use my figure instead of the price feed's" and
leaving the box unchanged saves that adjusted figure. If the number in the box is
already per new unit, tick "This figure is already per unit after the split".
[Things that can go wrong](how-it-works.md#expected-yearly-dividends).

## Import the spreadsheet

```mermaid
flowchart TD
  X["Your .xlsx download"] --> C["Check this file"]
  C -->|"problems"| P["List of rows to put right"]
  P -->|"fix and download again"| X
  C -->|"readable"| S["What would be imported and changed"]
  S -->|"choose the same file and confirm"| K{"App already holds data?"}
  K -->|"yes, and you tick delete"| B["Back up, then delete"]
  K -->|"no"| I["Import"]
  B --> I
  I --> R["Report: app's figures beside the spreadsheet's"]
```

Do not import into a demo database: demo data counts as data.

1. In Google Sheets, choose File, Download, Microsoft Excel (.xlsx).
2. In the app, open More, then Import from spreadsheet. Leave "Leave out crypto
   holdings" ticked or not, choose the file and press "Check this file". Nothing
   is written yet: you see what would be imported, or the rows to put right.
3. Choose the same file again and press the import button.
4. Read the report. If the spreadsheet had crypto rows, it says whether they
   were left out or included. It compares the app's units, cost, realised gain and dividends
   with the spreadsheet's: for each instrument, each transaction row and each
   market's totals. A difference is listed with both figures and the first row
   where they part. An instrument the spreadsheet shows no figures for is counted
   as not compared. The report also lists the formulas that show how the
   spreadsheet converts currencies and totals cash; send those to whoever
   maintains the app.

![Import check showing what would be imported](images/import-check.png)

![Import report saying the app's figures match the spreadsheet's](images/import-report.png)

The spreadsheet's other holdings arrive under Other assets with the type "fund";
open one to change it.

Some rows are not copied as they stand. They are listed before you confirm, and on
the report:

- **Crypto** is left out unless you untick the box before checking: a Stock
  Summary row whose `Category` (the sector) is Crypto, its transactions, and the
  Cash Register rows that name it. You can also add crypto instruments by hand.
- A ticker written with a colon before an exchange suffix the price feed uses
  (`ABCD:L`, `ABCD:SI`) is imported with a dot (`ABCD.L`). Any other ticker with a
  colon is left as it is: a prefix form such as `LON:ABCD` (correct it to
  `ABCD.L`), or a pair such as `BTC:USD` (to `BTC-USD`). Correct it under "Edit
  details" on the instrument's page.
- A sell of more units than were held sells what was held.
- A `Cumulative Units` figure that does not follow from the one above it (a
  running total typed over) is not used: the Buy, Sell and Split rows are.

After either of the last two, differences in units, cost and realised gain, on
that row, on later ones and in the instrument's and market's figures, are shown
under "Changed on import". Anything else, such as dividends or an earlier row,
counts as a difference.

The file is read and not stored. The limit is 10 MB. The `Yrly` tab and the bonus
splitting table are not imported.

**Importing again** (say after correcting the spreadsheet): before you press the
import button, tick "Delete everything in the app and import again". Checking a
file needs no tick. Ticking it removes all that the app holds, including what you
entered since, after first saving
`backups/before-import-<date>-<time>.sqlite3` in the data folder.

### Markets and the import

The spreadsheet's tabs are of the SGD, USD, UK and TWD markets. If one it has
instruments for was removed, the import adds it again; if it is hidden, it is
shown again; if its currency was changed, it is set back. The check page says so
before anything is written. Deleting what is in the app to import again keeps
your markets.

## Export your data

More, then Export, downloads one workbook (`.xlsx`) or CSV files in a `.zip`.
Take the workbook to open it in a spreadsheet. The file holds real figures even
while amounts are hidden, and nothing protects it once downloaded. What is in it,
and what is left out, is under [Export](deployment.md#export).

## Restore from a backup

There are two kinds of copy to restore from.

- A database backup, from the data folder's `backups/`: the whole database as it
  was. Follow the steps under
  [The daily job and backups](deployment.md#the-daily-job-and-backups).
- An export you downloaded as CSV files: see below.

## Restore from an export

Restoring deletes everything in the app and puts back what the export holds. It
never merges the two.

1. More, then Export, then "Restore from an export".
2. Choose the `.zip` and press "Check this file". Nothing changes yet. The page
   shows how many records the file holds and how many the app holds now.
3. Choose the same file again, tick "Delete everything in the app and restore
   this export", and press the button that names the transactions and history
   rows.

![Restore check: how many records the file holds beside how many the app holds](images/restore-check.png)

A check is good for an hour, in the login that made it; after that, check the
file again.

A backup is taken first, as `backups/before-restore-<date>-<time>.sqlite3`, and
the page that follows names it. Every row is compared with what was read from the
file; if anything differs or fails, nothing is changed. An export made by an
earlier version of the app is brought up to date first, as an upgrade would do,
and the page says so.

If the export has no history row for today, there is none until the daily job
next runs or the app is restarted.

- Only `restore.json` inside the `.zip` is read. Editing the CSV files has no
  effect.
- The workbook cannot be restored, nor can a `.zip` downloaded before restoring
  was added.
- Your login name and password stay as they are; they are never in an export.
  The log of price refreshes and the last undo are not in one either, so the
  summary shows no time of last refresh until you refresh.
- A page opened before a restore, or before an import that deletes first, saves
  nothing afterwards: the app says the portfolio or its markets changed. Open the
  page again.
- Demo mode has no restore.
