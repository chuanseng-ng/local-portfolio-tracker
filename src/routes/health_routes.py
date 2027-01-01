"""What must answer without a login: the container's health check, and the
icon that browsers ask for at a fixed address."""

from __future__ import annotations

from flask import Blueprint, current_app
from flask.typing import ResponseReturnValue

bp = Blueprint("health", __name__)


@bp.get("/healthz")
def healthz() -> ResponseReturnValue:
    return {"status": "ok"}


@bp.get("/favicon.ico")
def favicon() -> ResponseReturnValue:
    return current_app.send_static_file("icons/icon-32.png")
