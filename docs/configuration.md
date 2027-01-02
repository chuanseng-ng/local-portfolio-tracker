# Configuration

All settings are environment variables. They are read once, at start: restart
the app (or recreate the container) after changing one. There is no config file.

| Variable | Default | Meaning |
| --- | --- | --- |
| `PORTFOLIO_ADMIN_USERNAME` | none, required | The one login's user name. |
| `PORTFOLIO_ADMIN_PASSWORD_HASH` | none, required | A werkzeug scrypt hash of the password (see below), never the password itself. |
| `PORTFOLIO_SECRET_KEY` | none, required | Signs the session cookie. A long random string, e.g. from `openssl rand -hex 32`. Changing it logs everyone out. |
| `PORTFOLIO_ALLOW_REMOTE` | `false` | `false`: only the computer running the app is answered. **The container needs `true`**, because a request through a published port comes from outside the container. Without it every such request gets a 403, while the container's own health check still passes. |
| `PORTFOLIO_SECURE_COOKIES` | `false` | `true` sends the session cookie over HTTPS only. Set it only when you open the app by HTTPS: over plain `http://` you could then not stay logged in. |
| `PORTFOLIO_DATA_DIR` | `./data` (`/app/data` in the image) | Where the database, `portfolio.db`, is kept. |
| `PORTFOLIO_PORT` | `7171` | `PORTFOLIO_PORT` applies when running `python src/main.py` directly; the container image always listens on 7171 inside the container, and the host port is chosen by the port mapping (e.g. `-p 8000:7171`). |
| `PORTFOLIO_TIMEZONE` | `Asia/Singapore` | The IANA name of your time zone, e.g. `Europe/London`. It decides what "today" is: the latest date a transaction can have, the date of a manual price and when prices and rates are old. The server's and the browser's own zones are not used. |
| `PORTFOLIO_DEMO` | `false` | `true` fills a database that holds nothing yet (no instruments, transactions, cash, other holdings, balances or history) with invented data: holdings, cash, other holdings and about 13 months of daily history. Use a data directory of its own: demo rows are not marked, so they cannot be told from yours afterwards. Demo mode uses a stand-in price feed and never calls Yahoo. |
| `PORTFOLIO_FEED` | `yahoo` | Where prices and exchange rates come from. `yahoo` asks Yahoo Finance's unofficial interface, which may stop working; only the ticker or currency pair is sent (with a span of dates, for past exchange rates). `off` fetches nothing. The price of a holding marked as expired is not asked for. |
| `PORTFOLIO_DAILY_JOB_TIME` | `00:05` | The time of day, 24-hour `HH:MM` in `PORTFOLIO_TIMEZONE`, of the daily job: price fetch, the day's totals and a backup (see [deployment](deployment.md#the-daily-job-and-backups)). |

With `yahoo`, the same request for a ticker also brings its dividends. The
expected yearly dividend is their trailing 12 months: special one-off payments
are counted, accumulating funds show none, and a payment the feed has missed
shows only as a lower count on the instrument's page. You can type your own
figure there; it is used until the feed has a newer payment.

A payment whose date shifts by a few days between years can drop out of the 12
months, or be counted twice, for a short while. Shares quoted in pence are not
read unless the feed names the dividend's currency. Real feed answers have not
been checked from the development environment, so look over the first refresh.
If the feed refuses the request that includes dividends, the price alone is
asked for.

Demo data is added only to a database that holds nothing yet: to get what is new
in a demo made earlier with `make demo`, delete `data/demo`. `make run` keeps your
own records in `data/`.

A true/false setting accepts `true`, `false`, `1`, `0`, `yes`, `no`, `on`, `off`.

The container also reads two settings of its own:

| Variable | Default | Meaning |
| --- | --- | --- |
| `PUID` | `100` | User id the app runs as, and that owns `/app/data`. |
| `PGID` | `101` | Group id, likewise. |

## The password hash

From a checkout:

```sh
cd src && uv run python -m setup.config
```

From the image:

```sh
docker run --rm -it portfolio-tracker python -m setup.config
```

It asks for the password twice and prints one line starting `scrypt:`. The hash
contains `$` characters:

- in a shell, put it in **single quotes**;
- in a Compose file or a `.env` file read by Compose, write each `$` as `$$`;
- in Synology Container Manager's environment form, paste it as it is, without
  quotes.
