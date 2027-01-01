.PHONY: run demo test lint

# Both need PORTFOLIO_SECRET_KEY, PORTFOLIO_ADMIN_USERNAME and
# PORTFOLIO_ADMIN_PASSWORD_HASH (make a hash with:
# cd src && uv run python -m setup.config).
run:
	uv run python src/main.py

# Demo data is kept apart from real data.
demo:
	PORTFOLIO_DEMO=true PORTFOLIO_DATA_DIR=data/demo uv run python src/main.py

test:
	uv run pytest -q

lint:
	uv run ruff check .
	uv run ruff format --check .
	uv run mypy
