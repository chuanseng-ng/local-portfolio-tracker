# Security notes

## Sessions

Sessions are signed cookies held by the browser, so a copy of a cookie taken before logging out can still be replayed until it expires or the password is changed.

## The price feed

The server asks only `query1.finance.yahoo.com`, over HTTPS, and follows no redirect. It sends a ticker or currency pair and a generic user agent, so Yahoo learns which symbols are asked for and from which address. What comes back is treated as untrusted. `PORTFOLIO_FEED=off` stops all of it.

## Backups

The daily copies in `backups/` hold everything the database does, unencrypted, readable by the app's user only. Protect the data folder, and any copy of it, accordingly.

## Login lockout behind a proxy

Failed logins are counted per client address. Behind a proxy such as `tailscale serve`, every device arrives from the same address, so all of them share one counter: five wrong passwords within 15 minutes from any one of them locks all of them out until the 15 minutes have passed. The count is held in memory, so restarting the app clears it.
