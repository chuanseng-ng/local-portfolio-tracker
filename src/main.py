"""Application factory and waitress entry point."""

from __future__ import annotations

import mimetypes
import os
import sys
from contextlib import closing
from datetime import date, timedelta

from flask import Flask, redirect, render_template, request, session, url_for
from flask.typing import ResponseReturnValue
from flask_wtf import CSRFProtect
from flask_wtf.csrf import CSRFError
from waitress import serve
from werkzeug.exceptions import (
    BadRequest,
    Forbidden,
    InternalServerError,
    MethodNotAllowed,
    NotFound,
    RequestEntityTooLarge,
)

from demo.seed import demo_closes, demo_quotes, seed
from domain.snapshot_scope import classify
from feed.base import Feed
from feed.fake import FakeFeed
from feed.yahoo import YahooFeed
from jobs.daily import start_scheduler
from routes import (
    auth_routes,
    cash_routes,
    expiry_routes,
    export_routes,
    health_routes,
    history_routes,
    holdings_routes,
    import_routes,
    instrument_routes,
    market_routes,
    other_assets_routes,
    refresh_routes,
    restore_routes,
    stale,
    summary_routes,
    transaction_routes,
    uploads,
    yearly_routes,
)
from routes.errors import error_page
from routes.portfolio import plain
from setup import clock
from setup.auth import (
    SESSION_USER_KEY,
    LoginLimiter,
    SessionInterface,
    make_local_only_guard,
    require_login,
)
from setup.config import Config, ConfigError
from setup.db import DB_FILENAME, close_db, connect, migrate
from setup.money import (
    fmt_axis,
    fmt_money,
    fmt_pct,
    fmt_price,
    fmt_share,
    fmt_units,
    shown_gain,
    trend,
)
from setup.security_headers import init_security_headers

# Not in every system's table, and the manifest is served as a plain file.
mimetypes.add_type("application/manifest+json", ".webmanifest")

# Above the largest upload the app accepts; the Dockerfile says the same.
INBUF_OVERFLOW = 12 * 1024 * 1024


def _fmt_date(day: date) -> str:
    """For example "2 Jan 2024"."""
    return f"{day.day} {day:%b %Y}"


def _csrf_failed(_error: CSRFError) -> ResponseReturnValue:
    # A download asked for after the session ran out: the export page asks for
    # the login and then is itself. Nothing was to be saved.
    if request.blueprint == export_routes.bp.name and SESSION_USER_KEY not in session:
        return redirect(url_for("export.show"))
    # The session is left alone: a stale form must not log anyone out.
    return render_template("csrf_error.html"), 400


def _not_found(_error: NotFound) -> ResponseReturnValue:
    return render_template("not_found.html"), 404


def _forbidden(_error: Forbidden) -> ResponseReturnValue:
    return render_template("forbidden.html"), 403


def _prepare_database(config: Config) -> None:
    config.data_dir.mkdir(parents=True, exist_ok=True)
    with closing(connect(config.data_dir / DB_FILENAME)) as conn:
        migrate(conn)
        classify(conn, config.timezone, config.daily_job_time)
        if config.demo:
            # Only fills a database that has no instruments.
            seed(conn, today=clock.today(config))


def _feed(config: Config) -> Feed | None:
    """The configured price feed; None when fetching is switched off."""
    if config.feed == "off":
        return None
    if config.demo:
        # Demo data never goes to the network.
        day = clock.today(config)
        return FakeFeed(demo_quotes(day), closes=demo_closes(day))
    return YahooFeed(today=lambda: clock.today(config))


def create_app(config: Config, feed: Feed | None = None) -> Flask:
    """``feed`` stands in for the configured one, in tests."""
    _prepare_database(config)
    app = Flask(__name__)
    app.request_class = uploads.UploadRequest
    app.secret_key = config.secret_key
    app.session_interface = SessionInterface()
    app.config.update(
        # Browsers share cookies across ports of one host, so the default name
        # "session" would clash with other apps on the same NAS.
        SESSION_COOKIE_NAME="portfolio_session",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=config.secure_cookies,
        PERMANENT_SESSION_LIFETIME=timedelta(hours=12),
        MAX_CONTENT_LENGTH=1024 * 1024,
        # A token lasts as long as its session, so a form left open still works.
        WTF_CSRF_TIME_LIMIT=None,
    )
    app.extensions["portfolio_config"] = config
    app.extensions["login_limiter"] = LoginLimiter()
    app.extensions["feed"] = feed or _feed(config)

    app.teardown_appcontext(close_db)
    init_security_headers(app)
    # Order matters: refuse remote clients before anything else looks at them.
    app.before_request(make_local_only_guard(config.allow_remote))
    # Before CSRF protection, which reads the form.
    app.before_request(uploads.admit_upload)
    CSRFProtect(app)
    app.register_error_handler(RequestEntityTooLarge, uploads.too_large)
    app.register_error_handler(CSRFError, _csrf_failed)
    app.register_error_handler(NotFound, _not_found)
    app.register_error_handler(Forbidden, _forbidden)
    for unworded in (BadRequest, MethodNotAllowed, InternalServerError):
        app.register_error_handler(unworded, error_page)
    app.before_request(require_login)
    # After the login's, and refusing what was made for another portfolio.
    app.before_request(stale.refuse_stale_form)
    app.register_error_handler(stale.Replaced, stale.refusal)
    app.add_template_global(stale.field, "generation_field")

    for helper in (
        fmt_axis,
        fmt_money,
        fmt_pct,
        fmt_price,
        fmt_share,
        fmt_units,
        shown_gain,
        trend,
    ):
        app.add_template_global(helper)
    app.add_template_global(_fmt_date, "fmt_date")
    app.add_template_global(plain)

    for module in (
        auth_routes,
        health_routes,
        summary_routes,
        history_routes,
        yearly_routes,
        holdings_routes,
        instrument_routes,
        expiry_routes,
        transaction_routes,
        cash_routes,
        other_assets_routes,
        market_routes,
        refresh_routes,
        import_routes,
        export_routes,
        restore_routes,
    ):
        app.register_blueprint(module.bp)
    return app


def _config() -> Config:
    try:
        return Config.from_env(os.environ)
    except ConfigError as error:
        sys.exit(f"Configuration error: {error}")


def app_from_env() -> Flask:
    """The app that is served, with its daily job: for the image's waitress.

    ``create_app`` alone starts no job, so that tests never do.
    """
    app = create_app(_config())
    start_scheduler(app)
    return app


def main() -> None:
    app = app_from_env()
    config: Config = app.extensions["portfolio_config"]
    host = "0.0.0.0" if config.allow_remote else "127.0.0.1"  # noqa: S104
    # A request up to this size is held in memory, so that a workbook to import
    # is never written to disk.
    serve(app, host=host, port=config.port, inbuf_overflow=INBUF_OVERFLOW)


if __name__ == "__main__":
    main()
