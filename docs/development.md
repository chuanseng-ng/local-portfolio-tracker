# Development

```sh
uv sync --extra dev
make test    # uv run pytest -q
make lint    # ruff check, ruff format --check, mypy
```

The browser tests need Chromium for Playwright
(`uv run playwright install --with-deps chromium`), or set
`PLAYWRIGHT_CHROMIUM_PATH` to one you have. `uv run pytest -q --ignore=tests/e2e`
leaves them out.

CI runs on every push and pull request (`.github/workflows/ci.yml`), as two jobs
side by side. One runs lint, format check, type check and all tests. The other
builds the image, runs it in demo mode and asks it for `/healthz` and `/login`.

## Project layout

| Path | What is there |
| --- | --- |
| `src/main.py` | Builds the Flask app; entry point |
| `src/routes/` | One module per page or form |
| `src/domain/` | The calculations: ledger, pricing, summary, history, yearly |
| `src/repository/` | Reading and writing the database |
| `src/setup/` | Settings, login, security headers, database and migrations |
| `src/feed/` | The Yahoo feed and a stand-in for tests and demo |
| `src/jobs/` | The daily job and backups |
| `src/importer/`, `src/export/`, `src/restore/` | Spreadsheet import, export and restore |
| `src/demo/` | The invented portfolio |
| `src/templates/`, `src/static/` | Pages, styles, scripts, vendored assets |
| `docker/` | Container entrypoint |
| `tests/` | Unit tests, and browser tests in `tests/e2e/` |

The screenshots in the documents are described in
[images](images/README.md).
