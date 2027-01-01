"""Application factory and waitress entry point."""

from __future__ import annotations

import os
import sys
from datetime import timedelta

from flask import Flask, render_template
from flask.typing import ResponseReturnValue
from flask_wtf import CSRFProtect
from waitress import serve

from routes import auth_routes, health_routes
from setup.auth import (
    LoginLimiter,
    login_required,
    make_local_only_guard,
    require_login,
)
from setup.config import Config, ConfigError
from setup.security_headers import init_security_headers


@login_required
def _home() -> ResponseReturnValue:
    # Placeholder until the summary page exists.
    return render_template("base.html")


def create_app(config: Config) -> Flask:
    app = Flask(__name__)
    app.secret_key = config.secret_key
    app.config.update(
        # Browsers share cookies across ports of one host, so the default name
        # "session" would clash with other apps on the same NAS.
        SESSION_COOKIE_NAME="portfolio_session",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=config.secure_cookies,
        PERMANENT_SESSION_LIFETIME=timedelta(hours=12),
        MAX_CONTENT_LENGTH=1024 * 1024,
    )
    app.extensions["portfolio_config"] = config
    app.extensions["login_limiter"] = LoginLimiter()

    init_security_headers(app)
    # Order matters: refuse remote clients before anything else looks at them.
    app.before_request(make_local_only_guard(config.allow_remote))
    CSRFProtect(app)
    app.before_request(require_login)

    app.register_blueprint(auth_routes.bp)
    app.register_blueprint(health_routes.bp)
    app.add_url_rule("/", "home", _home)
    return app


def main() -> None:
    try:
        config = Config.from_env(os.environ)
    except ConfigError as error:
        sys.exit(f"Configuration error: {error}")
    host = "0.0.0.0" if config.allow_remote else "127.0.0.1"  # noqa: S104
    serve(create_app(config), host=host, port=config.port)


if __name__ == "__main__":
    main()
