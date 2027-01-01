"""Login gate, credential check, lockout and the local-only guard."""

from __future__ import annotations

import hmac
import threading
import time
from collections import deque
from collections.abc import Callable
from functools import wraps
from urllib.parse import urlsplit

from flask import abort, redirect, request, session, url_for
from flask.typing import ResponseReturnValue
from werkzeug.security import check_password_hash

from setup.config import Config

SESSION_USER_KEY = "user"
MAX_FAILURES = 5
WINDOW_NS = 15 * 60 * 1_000_000_000
# Bounds memory if many different addresses fail to log in.
_MAX_TRACKED = 10_000
# Every other endpoint needs a login, whether or not it is decorated.
PUBLIC_ENDPOINTS = frozenset({"auth.login", "health.healthz", "static"})
_LOCAL_ADDRESSES = frozenset({"127.0.0.1", "::1"})


def _redirect_to_login() -> ResponseReturnValue:
    return redirect(url_for("auth.login", next=request.path))


def require_login() -> ResponseReturnValue | None:
    """before_request hook: default-deny for anything not public."""
    if request.endpoint in PUBLIC_ENDPOINTS or session.get(SESSION_USER_KEY):
        return None
    return _redirect_to_login()


def login_required[**P](
    view: Callable[P, ResponseReturnValue],
) -> Callable[P, ResponseReturnValue]:
    @wraps(view)
    def wrapped(*args: P.args, **kwargs: P.kwargs) -> ResponseReturnValue:
        if not session.get(SESSION_USER_KEY):
            return _redirect_to_login()
        return view(*args, **kwargs)

    return wrapped


def make_local_only_guard(allow_remote: bool) -> Callable[[], None]:
    def guard() -> None:
        if not allow_remote and request.remote_addr not in _LOCAL_ADDRESSES:
            abort(
                403,
                "Only this computer may connect. Set PORTFOLIO_ALLOW_REMOTE=true "
                "to allow network access.",
            )

    return guard


def check_credentials(config: Config, username: str, password: str) -> bool:
    # Both checks always run, so timing does not reveal which one failed.
    username_ok = hmac.compare_digest(username.encode(), config.admin_username.encode())
    password_ok = check_password_hash(config.admin_password_hash, password)
    return username_ok and password_ok


def safe_next_url(target: str | None) -> str:
    """Return target if it is a path on this site, otherwise "/"."""
    if (
        not target
        or not target.startswith("/")
        or target.startswith(("//", "/\\"))
        or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in target)
    ):
        return "/"
    parts = urlsplit(target)
    return "/" if parts.scheme or parts.netloc else target


class LoginLimiter:
    """At most MAX_FAILURES failed logins per client in a sliding window.

    In memory and per process, which suits a single-user app.
    """

    def __init__(self, clock: Callable[[], int] = time.monotonic_ns) -> None:
        self._clock = clock
        self._attempts: dict[str, deque[int]] = {}
        self._lock = threading.Lock()

    def register_attempt(self, key: str) -> bool:
        """Count one attempt; False if the client is locked out.

        Counting before the password is checked stops parallel requests from
        getting extra guesses. reset() forgets the count after a success.
        """
        with self._lock:
            now = self._clock()
            stamps = self._attempts.get(key)
            if stamps is None:
                if len(self._attempts) >= _MAX_TRACKED:
                    del self._attempts[next(iter(self._attempts))]
                stamps = self._attempts[key] = deque()
            while stamps and stamps[0] <= now - WINDOW_NS:
                stamps.popleft()
            if len(stamps) >= MAX_FAILURES:
                return False
            stamps.append(now)
            return True

    def reset(self, key: str) -> None:
        with self._lock:
            self._attempts.pop(key, None)
