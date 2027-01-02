# Security notes

## Protections

The login locks after repeated wrong passwords, forms carry CSRF protection and pages are served with a strict content security policy. No page loads anything from another site.

## Sessions

Sessions are signed cookies held by the browser, so a copy of a cookie taken before logging out can still be replayed until it expires or the password is changed.

Each page answered to a signed-in browser renews the cookie. Icons and static files do not, but a signed-in page that is still being answered while you log out can log the browser back in.

## The price feed

The server asks only `query1.finance.yahoo.com`, over HTTPS, and follows no redirect. It sends a ticker or currency pair, for past exchange rates a span of dates (a year and the week before it), and a generic user agent, so Yahoo learns which symbols are asked for, which years you sold or were paid in a foreign currency, and from which address. What comes back is treated as untrusted. `PORTFOLIO_FEED=off` stops all of it.

## Backups

The daily copies in `backups/` hold everything the database does, unencrypted, readable by the app's user only. Protect the data folder, and any copy of it, accordingly. The same goes for the `before-import-…` and `before-restore-…` copies, which are kept until you delete them.

## The spreadsheet import

Only a signed-in user can upload, and only to this page and the restore page may a request be larger than 1 MB (up to about 10 MB). The file is treated as untrusted: its size, unpacked size (in all and for each part inside it), the number of elements in a part, sheets, rows and the time taken to read it (30 seconds) are limited; two sheets may not share a part; macros and password protection are refused; XML is read through `defusedxml`; formulas are kept as text and never evaluated; what is echoed from it is escaped and none of it is logged. The app keeps the file in memory and does not store it. The imported figures, the file's name and the collected formula text are stored in the database.

The limits above still let one file cost a few hundred MB of memory for some tens of seconds while it is read, and the time limit cannot interrupt the library while it first opens the file.

## Restoring an export

The `.zip` is treated as untrusted and kept in memory only. Nothing is unpacked to disk and no name in it is used as a path; only `restore.json` is unpacked. The file is refused if it is over 10 MB, has more than 100 members, says it unpacks to more than 128 MB in all, holds more than 64 MB of `restore.json` or a single value of more than 32 million characters, is encrypted, uses a compression other than deflate, or holds a path leading outside or another archive. The JSON may hold only text, whole numbers and nothing, and a limited number of them. Table and column names are taken from the app's own schema, never from the file. None of the file is logged. Restoring needs the signed-in user, the form's token, the app's signature from the check of that same file, made in the same login within the last hour, and a ticked box, takes a backup first, and replaces everything in one transaction. A file that passes the checks is believed: whoever can sign in and restore can replace your records.

A small upload can still be costly. In a test on one machine, a file of 900,000 price rows (2 MB as a `.zip`) took the process to about 320 MB of memory for 7 seconds while it was checked, and to about 550 MB for 12 seconds when it was restored; a 61 kB `.zip` holding a figure of 60 million digits took it to about 210 MB before it was refused. A figure longer than the app could have stored (about 1 MB) is refused before it is read as a number. These are measurements, not a guaranteed ceiling.

## What the server accepts before login

The server (waitress) receives a whole request before the app sees it, so before it can ask who is sending it. A request body of up to 12 MB is held in memory until then; a larger one is written to a temporary file (waitress accepts up to 1 GB by default) and deleted when the request ends. This is so on every address, signed in or not, and applies to each connection at once (up to 100 by default). On a NAS, anyone who can reach the port can therefore use up memory and temporary disk space without a password, enough to slow or stop the app and other services. The app is meant to be reached only over Tailscale: do not forward its port from your router or publish it to the internet.

## Login lockout behind a proxy

Failed logins are counted per client address. Behind a proxy such as `tailscale serve`, every device arrives from the same address, so all of them share one counter: five wrong passwords within 15 minutes from any one of them locks all of them out until the 15 minutes have passed. The count is held in memory, so restarting the app clears it.
