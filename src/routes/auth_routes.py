"""Log in and log out."""

from __future__ import annotations

from flask import (
    Blueprint,
    current_app,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from flask.typing import ResponseReturnValue

from setup.auth import (
    SESSION_USER_KEY,
    LoginLimiter,
    check_credentials,
    login_required,
    safe_next_url,
)
from setup.config import Config

bp = Blueprint("auth", __name__)


@bp.route("/login", methods=["GET", "POST"])
def login() -> ResponseReturnValue:
    if request.method == "GET":
        return render_template("login.html")
    config: Config = current_app.extensions["portfolio_config"]
    limiter: LoginLimiter = current_app.extensions["login_limiter"]
    client = request.remote_addr or "unknown"
    if not limiter.register_attempt(client):
        error = "Too many attempts. Wait 15 minutes, then try again."
        return render_template("login.html", error=error), 429
    username = request.form.get("username", "")
    if not check_credentials(config, username, request.form.get("password", "")):
        error = "Wrong username or password"
        return render_template("login.html", error=error, username=username)
    limiter.reset(client)
    session.clear()
    session.permanent = True
    session[SESSION_USER_KEY] = config.admin_username
    return redirect(safe_next_url(request.args.get("next")))


@bp.post("/logout")
@login_required
def logout() -> ResponseReturnValue:
    session.clear()
    return redirect(url_for("auth.login"))
