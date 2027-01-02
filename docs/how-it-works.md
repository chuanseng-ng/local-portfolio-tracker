# How it works

The calculation rules, with invented figures.

## Contents

- [From a transaction to the pages](#from-a-transaction-to-the-pages)
- [Cost, gains and splits](#cost-gains-and-splits)
- [Which price is used](#which-price-is-used)
- [Foreign amounts](#foreign-amounts)
- [What is left out](#what-is-left-out)
- [Expected yearly dividends](#expected-yearly-dividends)
- [The daily job and the history](#the-daily-job-and-the-history)
- [Two ways to restore](#two-ways-to-restore)
- [Markets](#markets)

## From a transaction to the pages

Only what you record is stored. Units, cost and gains are worked out from the
transactions each time a page is opened. History is the exception: one row of
totals is written each day and left as it was, and the daily rows imported from
the spreadsheet are kept with them.

```mermaid
flowchart TD
  T["Transaction saved"] --> DB[("Transactions")]
  T -->|"if ticked"| C[("Cash ledger")]
  X["Restore from an export"] -->|"backup, then replace all records"| DB
  F["Price feed: prices, dividends, rates"] --> PR[("Prices, and rates by day")]
  DB -->|"days that need a past rate"| F
  DB --> P["Position: units, cost, realised, dividends"]
  PR -->|"latest"| V["Valuation"]
  PR -->|"rate of each day"| P
  P --> V
  V --> S["Summary and holdings"]
  C --> S
  O["Other assets"] --> S
  V --> H[("Daily history row")]
  C --> H
  O --> H
```

CPF and SRS balances are on the summary but not in history rows. A restore
replaces the cash ledger, other assets, history, prices and rates too.

## Cost, gains and splits

Transactions of one instrument are replayed in date order, and in the order
entered within a day. All sums are in the instrument's own currency.

| Type | Effect |
| --- | --- |
| Buy | Units up. Cost up by units × price + fees. |
| Sell | Units down. Cost down in the same proportion. Realised gain up by units × price − fees − the cost removed. |
| Div | Dividends collected up by units × amount per unit. |
| Split | Units multiplied by new ÷ old (rounded to 8 places). Cost unchanged. |

Worked example:

| Step | Arithmetic | Units | Cost | Average cost | Realised |
| --- | --- | --- | --- | --- | --- |
| Buy 100 at 10.00, fees 5 | 100 × 10 + 5 | 100 | 1,005.00 | 10.05 | 0.00 |
| Buy 50 at 13.00, fees 5 | + 50 × 13 + 5 | 150 | 1,660.00 | 11.0667 | 0.00 |
| Sell 60 at 14.00, fees 6 | proceeds 834, cost removed 664 | 90 | 996.00 | 11.0667 | +170.00 |
| Split 2 for 1 | units × 2 | 180 | 996.00 | 5.5333 | +170.00 |
| Div 0.25 a unit | 180 × 0.25 | 180 | 996.00 | 5.5333 | +170.00 |

The dividend adds 45.00 to dividends collected. At a price of 6.00 the value is
1,080.00, unrealised +84.00 (8.43% of cost).

- Selling everything removes the whole cost, so a closed holding keeps no
  remainder.
- You cannot sell more than was held on the date of the sale, counting the
  transactions before it. A change to an earlier transaction that would break a
  later sale is refused for the same reason.
- An expiry is a sale of every unit at nothing: the cost becomes a realised loss
  and no cash moves.

## Which price is used

```mermaid
flowchart TD
  L{"Marked not listed?"}
  L -->|"yes"| M["Use the typed price, if any"]
  L -->|"no"| A{"Has a typed price?"}
  A -->|"no"| F["Use the feed price, if any"]
  A -->|"yes"| C{"Feed price dated later?"}
  C -->|"yes"| U["Use the feed price"]
  C -->|"no, or same day"| T["Use the typed price"]
```

- A typed price is dated the day you save it, or, when imported, the day the
  spreadsheet gives.
- A price dated before a split is divided by the split ratio. A price of the
  split's own day is taken as already split.
- A feed price more than 4 days old, or whose latest fetch failed, is marked.
- A ticker quoted in another currency than its market's can be accepted when you
  add it. The feed price is then converted at the latest rate, and the holding
  says so. With no rate from the last 7 days, no price is stored.

## Foreign amounts

Totals are in S$, at two sorts of rate:

- **What is true now** (value, the cost of what you hold, unrealised gain,
  expected dividends and other holdings) is converted at the one latest rate on
  file, whatever its age. The summary names the rate and its date, and warns when
  it is old.
- **What happened on a day** (a dividend, and the gain of a sale or an expiry) is
  converted at that day's rate, or the last one in the 7 days before it.

| Invented, latest US$ 1 = S$ 1.30 | US$ | Rate | S$ |
| --- | --- | --- | --- |
| Cost of what is held | 996.00 | 1.30 | 1,294.80 |
| Value | 1,080.00 | 1.30 | 1,404.00 |
| Unrealised | +84.00 | 1.30 | +109.20 |
| Dividend paid on a day when US$ 1 = S$ 1.35 | 20.00 | 1.35 | 27.00 |

So exchange movements change the S$ value and cost, but not the percentage gain
of one holding or one market. The overall percentage gain and yield do move,
because each market's share of the total changes. An exchange movement is never
shown as a gain of its own. A realised gain is the gain in its own currency,
converted at the rate of the sale's day: what the currency itself gained or lost
while you held the units is not in it.

**Past rates.** A refresh asks the price feed for the rates of each year that has
a dividend or sale whose own day has none on file, until the feed has answered
about that day. It asks newest first, after the prices and within the same time
limit; a year that got no answer waits behind those not yet tried. So a figure
moves when its year's rates arrive, and then stays. An entry dated today can
still move until that day's final rate is stored. Filling in past rates never
replaces a rate already stored; only today's rate is updated by each refresh. A
past rate more than three times the middle one of the same answer, or less than a
third of it, is not stored.

**Where a day has no rate.** With none for the day or the 7 days before it, the
entry is converted at the latest one, and Yearly and History say how many are.
The app asks for those days again after 7 days. A currency with no rate at all is
left out of the totals.

The cash ledger is apart from all this: it keeps the rate each entry was made
with.

## What is left out

| Missing | Effect |
| --- | --- |
| No price for a holding | Out of value, cost, unrealised gain, expected dividends and yield. Realised gain and dividends collected stay. |
| No exchange rate for a market | The market is out of the totals, and the summary says so. |
| No rate for an other holding | That holding is out of the totals, and the summary says so. |
| Either rate when the daily job runs | No history row that day. The summary and History mention the skipped day only until a later day's row is saved. |

## Expected yearly dividends

Per unit, it is the sum of the payments the feed lists for the last 12 months
(trailing 12 months), times the units held. Yield on cost is that amount over cost.
For example, payments of 0.20 and 0.30 make 0.50 a unit; on 180 units that is
90.00, a yield of 9.04% on a cost of 996.00.

- Special one-off payments are counted; an accumulating fund shows none.
- Your own figure is used until the feed has a payment dated after the day you
  typed it, and whenever the feed shows no payments. A figure from the spreadsheet
  has no date, so the feed's payments replace it.
- A payment the feed has missed makes the total low. The holding's page shows how
  many payments were counted.
- A dividend paid in another currency than the holding's market is converted at
  the latest rate. Refresh prices and the daily job fetch that rate for what you
  hold, even if you hold nothing else in that currency. They ask for it after all
  the prices, so a rate that does not answer leaves no price unfetched. If it
  cannot be fetched and none from the last 7 days is stored, the feed's new figure
  is not taken: the one already in use, or yours, stays. Refresh prices names the
  missing rate. Adding or editing an instrument does not fetch it; the next
  refresh does.
- A payment whose date shifts by a few days between years can drop out of the 12
  months, or be counted twice, for a short while.
- Shares quoted in pence are not read unless the feed names the dividend's
  currency; type the figure yourself.
- A feed figure is dropped once its latest payment is more than a year old. A
  split recorded after the feed was last checked divides it, as for prices.
- A figure you typed before a split's date is divided by the split ratio (by each
  ratio in turn, if there are several); one typed on the split's day or later is
  used as typed. What you typed is kept, so editing or undoing the split needs
  nothing put back, and the holding's page says when it has been adjusted. A
  figure from the spreadsheet has no date and is not adjusted; the page says so
  once a split is recorded.
- Choosing your figure over the feed's dates it today. If you leave a
  split-adjusted figure unchanged when you do, the adjusted one is what is saved,
  to 6 decimal places.
- An unlisted instrument only ever uses the figure you type.

## The daily job and the history

```mermaid
sequenceDiagram
  participant J as Daily job
  participant F as Feed
  participant D as Database
  Note over J: 00:05 in your time zone
  J->>F: ask for prices and rates
  F-->>J: answers
  J->>D: store them
  J->>F: ask for past rates still missing
  F-->>J: answers
  J->>D: store those with none on file
  J->>D: write the day's history row
  J->>D: copy to backups
  Note over J,D: Refresh prices stores prices, rates and dividends, no history row
```

- A day is done once its history row exists. If the app was off, it finishes the
  day when it next starts that same day, without fetching a second time. Days it
  was off stay missing.
- A history row holds cost and value of holdings, other holdings and cash
  together, with cash, unrealised and realised gain, dividends collected and
  expected yearly dividends.
- Rows the app wrote before it counted other holdings and cash are marked
  "holdings only". History lists them but leaves them off its chart and change
  figure, as does the summary's chart, unless there are no other rows to draw.
  See [upgrading](deployment.md#upgrading).
- Rows are not recalculated when you later correct something.

The Yearly page is different: it is worked out from the transactions each time,
under the same average-cost rule, and its totals over all years are the summary's.
History's dividend bars are your dividend transactions by their dates. They run up
to today, even where the latest history row is older; the chart and table end at
that row, and the page then gives both ends of the dividend period, which is
longer than the range picked. Where the latest rows are marked "holdings only",
the chart ends before them and the table runs on, and the page gives both days.
Dividends dated after today are not counted.

## Two ways to restore

| From | What comes back | How |
| --- | --- | --- |
| A database backup | Everything, as it was | Stop the app and swap the file |
| An export (.zip) | Your records; not the log of price refreshes or the last undo | A page in the app |

An export's `restore.json` holds each table as stored: figures as their own text,
an empty text apart from a missing one. Restoring loads it into a scratch
database, upgrades and checks it, takes a backup, then replaces everything and
compares every row with what was read and upgraded. It never merges. Neither way
holds the login, which is configuration. The history comes back as it was: a row
for today that the export lacks is written by the next daily run or restart.

## Markets

A market is a name, a currency, a symbol and a place in the order. Each
instrument belongs to one, and its prices and amounts are in that market's
currency. SGD is the base and always exists.

- A market has a code that never changes and is not given to another market, so
  renaming changes nothing recorded. The codes of added markets begin with the
  currency, such as `HKD-9f3a21c4`; the "Market" column of a CSV file holds the
  code, and `markets.csv` gives its name.
- Hiding changes where a market is offered, not what is counted.
- A currency's rate is asked for once an instrument or an other holding is in it.
  With no rate, the amounts are left out of the totals, never taken at 1.
- The currency of a market with instruments is fixed: its stored amounts are in it.
- Markets are part of your data. Exports carry them and a restore puts them back
  as they were. An export made before markets could be changed restores the four
  the app started with. Deleting everything before an import keeps them.
