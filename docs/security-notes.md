# Security notes

## Sessions

Sessions are signed cookies held by the browser, so a copy of a cookie taken before logging out can still be replayed until it expires or the password is changed.

## Login lockout behind a proxy

Failed logins are counted per client address. Behind a proxy such as `tailscale serve`, every device arrives from the same address, so all of them share one counter: five wrong passwords within 15 minutes from any one of them locks all of them out until the 15 minutes have passed. The count is held in memory, so restarting the app clears it.
