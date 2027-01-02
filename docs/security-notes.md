# Security notes

## Sessions

Sessions are signed cookies held by the browser, so a copy of a cookie taken before logging out can still be replayed until it expires or the password is changed.

## The price feed

The server asks only `query1.finance.yahoo.com`, over HTTPS, and follows no redirect. It sends a ticker or currency pair, for past exchange rates the span of one year, and a generic user agent, so Yahoo learns which symbols are asked for, which years you sold or were paid in a foreign currency, and from which address. What comes back is treated as untrusted. `PORTFOLIO_FEED=off` stops all of it.

## Backups

The daily copies in `backups/` hold everything the database does, unencrypted, readable by the app's user only. Protect the data folder, and any copy of it, accordingly. The same goes for the `before-import-…` copies, which are kept until you delete them.

## The spreadsheet import

Only a signed-in user can upload, and only to this one page may a request be larger than 1 MB (up to about 10 MB). The file is treated as untrusted: its size, unpacked size (in all and for each part inside it), the number of elements in a part, sheets, rows and the time taken to read it (30 seconds) are limited; two sheets may not share a part; macros and password protection are refused; XML is read through `defusedxml`; formulas are kept as text and never evaluated; what is echoed from it is escaped and none of it is logged. The app keeps the file in memory and does not store it. The imported figures, the file's name and the collected formula text are stored in the database.

The limits above still let one file cost a few hundred MB of memory for some tens of seconds while it is read, and the time limit cannot interrupt the library while it first opens the file.

## What the server accepts before login

The server (waitress) receives a whole request before the app sees it, so before it can ask who is sending it. A request body of up to 12 MB is held in memory until then; a larger one is written to a temporary file (waitress accepts up to 1 GB by default) and deleted when the request ends. This is so on every address, signed in or not, and applies to each connection at once (up to 100 by default). On a NAS, anyone who can reach the port can therefore use up memory and temporary disk space without a password, enough to slow or stop the app and other services. The app is meant to be reached only over Tailscale: do not forward its port from your router or publish it to the internet.

## Login lockout behind a proxy

Failed logins are counted per client address. Behind a proxy such as `tailscale serve`, every device arrives from the same address, so all of them share one counter: five wrong passwords within 15 minutes from any one of them locks all of them out until the 15 minutes have passed. The count is held in memory, so restarting the app clears it.
