# Known limits and what is not verified

## Limits

**Use and data**

- One user. No second login, no sharing.
- There is no release yet, so an upgrade is not promised to carry an older
  database over. Back up first.
- Figures far beyond any real portfolio (such as stock splits of
  100,000,000,000,000,000,000 for one) are not guarded against everywhere. Pages
  then show enormous figures, and may fail.

**Prices and rates**

- The price feed is unofficial. It may change, limit you or stop; prices then stay
  as they were and you can type them in. It does not cover everything, so check
  after the first refresh which holdings still have no price.
- An exchange rate cannot be typed in. With the feed off, foreign holdings are
  left out of S$ totals unless a rate is already stored. A rate typed for a
  trade's cash entry is kept with that entry only.
- Where the feed has no rate for a past day, that dividend or sale is converted at
  the latest rate, and the Yearly and History pages say how many are.
- A yearly dividend per unit taken from the spreadsheet has no date, so a split
  you record later does not adjust it; the holding's page says so. Type the
  figure per new unit after the split.

**History and charts**

- History is not recalculated. Correcting an old transaction does not change the
  rows already written.
- Rows written before the app counted other holdings and cash are marked
  "holdings only" and left off the charts, not rebuilt.
- A range of more than 800 history rows is drawn from at most 800 of them. The
  table lists every row, and a shorter range reads every day of it.

**Export and restore**

- Restoring from an export replaces everything; it never merges.
- The workbook cannot be restored, nor can a `.zip` downloaded before restoring
  was added.
- A spreadsheet program can change values when it opens the CSV files, such as a
  ticker's leading zeros. Use the workbook to look at the data there.

**Security**

- A signed-in page still being answered while you log out can log the browser
  back in.
- A copy of the session cookie taken before logging out works until it expires or
  the password is changed.
- The server accepts a whole request before it knows who sent it; see
  [security notes](security-notes.md#what-the-server-accepts-before-login).

## Not verified

- Real answers from the price feed, dividends and past exchange rates included,
  have not been checked from the development environment. Look over prices and
  dividend figures after your first refresh.
- The authors have not run the Docker, Synology or Tailscale steps on a NAS. CI
  builds the image, starts it in demo mode and asks it for `/healthz` and
  `/login`.
- The pages have been tested in Chromium only.
