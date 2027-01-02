"""Shared fixtures. All credentials here are invented."""

import socket
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from flask import Flask
from flask.testing import FlaskClient
from werkzeug.security import generate_password_hash

from feed.fake import FakeFeed
from main import create_app
from setup import clock
from setup.config import DEFAULT_TIMEZONE, Config


def today() -> date:
    """The app's today, which need not be the machine's."""
    return clock.today_in(ZoneInfo(DEFAULT_TIMEZONE))


# The app's clock stands here for the whole run, noon on 2 January 2027 in
# Singapore, so that no result depends on when the run is. The tests' dated
# figures are around that day. A test that needs the clock to move sets its own.
NOW = datetime(2027, 1, 2, 4, tzinfo=UTC)

_STOPPED_CLOCK = pytest.MonkeyPatch()


# A hook, not a fixture: test modules read ``today()`` as they are collected.
def pytest_configure() -> None:
    _STOPPED_CLOCK.setattr(clock, "utc_now", lambda: NOW)


def pytest_unconfigure() -> None:
    _STOPPED_CLOCK.undo()


_LOOPBACK = ("127.0.0.1", "::1", "localhost")


def _is_local(host: object) -> bool:
    return host is None or host in _LOOPBACK


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """No test reaches beyond this machine: an attempt fails it."""
    connect, connect_ex = socket.socket.connect, socket.socket.connect_ex
    getaddrinfo = socket.getaddrinfo

    def check(host: object) -> None:
        if not _is_local(host):
            pytest.fail(f"a test tried to reach {host}")

    def guarded(real: Any) -> Any:
        def attempt(sock: socket.socket, address: Any) -> Any:
            # A path, for a socket of this machine's own, is not a tuple.
            if isinstance(address, tuple):
                check(address[0])
            return real(sock, address)

        return attempt

    def resolve(host: Any, *args: Any, **kwargs: Any) -> Any:
        check(host)
        return getaddrinfo(host, *args, **kwargs)

    monkeypatch.setattr(socket.socket, "connect", guarded(connect))
    monkeypatch.setattr(socket.socket, "connect_ex", guarded(connect_ex))
    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    # A proxy on this machine would be a way round the above.
    for name in ("http_proxy", "https_proxy", "all_proxy"):
        monkeypatch.delenv(name, raising=False)
        monkeypatch.delenv(name.upper(), raising=False)


USERNAME = "tester"
PASSWORD = "not-a-real-password"
PASSWORD_HASH = generate_password_hash(PASSWORD, method="scrypt")


@pytest.fixture
def config(tmp_path: Path) -> Config:
    return Config(
        admin_username=USERNAME,
        admin_password_hash=PASSWORD_HASH,
        secret_key="test-secret-key",
        allow_remote=False,
        secure_cookies=False,
        data_dir=tmp_path,
        port=7171,
        demo=False,
    )


@pytest.fixture
def app(config: Config) -> Flask:
    # A feed that knows nothing until a test gives it quotes: never the network.
    app = create_app(config, feed=FakeFeed({}))
    app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)
    return app


@pytest.fixture
def csrf_app(config: Config) -> Flask:
    app = create_app(config, feed=FakeFeed({}))
    app.config.update(TESTING=True)
    return app


@pytest.fixture
def client(app: Flask) -> FlaskClient:
    return app.test_client()


@pytest.fixture
def auth_client(app: Flask) -> FlaskClient:
    client = app.test_client()
    response = client.post("/login", data={"username": USERNAME, "password": PASSWORD})
    assert response.status_code == 302
    return client
