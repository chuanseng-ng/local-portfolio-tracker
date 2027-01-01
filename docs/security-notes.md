# Security notes

## Sessions

Sessions are signed cookies held by the browser, so a copy of a cookie taken before logging out can still be replayed until it expires or the password is changed.

## The price feed

The server asks only `query1.finance.yahoo.com`, over HTTPS, and follows no redirect. It sends a ticker or currency pair and a generic user agent, so Yahoo learns which symbols are asked for and from which address. What comes back is treated as untrusted. `PORTFOLIO_FEED=off` stops all of it.

## Backups

The daily copies in `backups/` hold everything the database does, unencrypted, readable by the app's user only. Protect the data folder, and any copy of it, accordingly. The same goes for the `before-import-…` copies, which are kept until you delete them.

## The spreadsheet import

Only a signed-in user can upload, and only to this one page may a request be larger than 1 MB (up to about 10 MB). The file is treated as untrusted: its size, unpacked size, sheets and rows are limited; macros and password protection are refused; XML is read through `defusedxml`; formulas are kept as text and never evaluated; what is echoed from it is escaped and none of it is logged. The app keeps the file in memory and does not store it. A file too large to accept (over 12 MB) is spooled to a temporary file by the server while it arrives, and deleted when the request ends. The imported figures, the file's name and the collected formula text are stored in the database.

## Login lockout behind a proxy

Failed logins are counted per client address. Behind a proxy such as `tailscale serve`, every device arrives from the same address, so all of them share one counter: five wrong passwords within 15 minutes from any one of them locks all of them out until the 15 minutes have passed. The count is held in memory, so restarting the app clears it.
