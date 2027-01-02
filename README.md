# Portfolio tracker

A self-hosted web app that keeps track of one person's investments: what you
hold, what it cost, what it is worth and what it has paid. It is for someone who
has been doing this in a spreadsheet and wants the sums done the same way every
time. Totals are in Singapore dollars. There is one login, one SQLite file and no
account with any service.

![Summary page: the total held, how it compares with its cost, and one bar for each market](docs/images/summary.png)

Every name and figure in the screenshots is invented.

## What it does

- Shows what you hold in each market and the gain or loss. It starts with SGD,
  USD, UK and TWD, and you can add, hide or remove markets.
- Records buys, sales, dividends and splits, with average cost.
- Keeps a cash ledger, other assets, and CPF and SRS balances.
- Draws history and shows dividends and realised gain for each year.
- Fetches prices once a day from Yahoo Finance's unofficial feed, or takes yours.
- Imports the old spreadsheet, and exports everything.
- Restores from an export, and backs its database up daily.
- Works on a phone, with a dark theme and a button that hides amounts.

## Try it with invented data

You need Python 3.12 or newer and [uv](https://docs.astral.sh/uv/).

```sh
export PORTFOLIO_SECRET_KEY="$(openssl rand -hex 32)"
export PORTFOLIO_ADMIN_USERNAME=admin
export PORTFOLIO_ADMIN_PASSWORD_HASH="$(cd src && uv run python -m setup.config)"  # asks twice
make demo
```

Open <http://127.0.0.1:7171>. For your own records use `make run`.

## Run it

It is made to run in a container on a Synology NAS and be reached over
Tailscale, not from the public internet.

```sh
docker build -t portfolio-tracker .
docker run --rm -it portfolio-tracker python -m setup.config   # makes the password hash
docker run -d --name portfolio --restart unless-stopped -p 7171:7171 \
  -e PORTFOLIO_ALLOW_REMOTE=true \
  -e PORTFOLIO_ADMIN_USERNAME=admin \
  -e 'PORTFOLIO_ADMIN_PASSWORD_HASH=scrypt:32768:8:1$...' \
  -e PORTFOLIO_SECRET_KEY='a long random string' \
  -v portfolio_data:/app/data \
  portfolio-tracker
```

[Deployment](docs/deployment.md) covers Synology, HTTPS, backups and upgrading.

## Status

There is no release yet, so back up before upgrading. Read the
[known limits](docs/limits.md) before you rely on a figure.

## Documentation

- [All documents](docs/README.md)
- [User guide](docs/user-guide.md): the pages and everyday tasks
- [How it works](docs/how-it-works.md): how each figure is calculated
- [Deployment](docs/deployment.md): install, upgrade, back up and restore
- [Security notes](docs/security-notes.md)
