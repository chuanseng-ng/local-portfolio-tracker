"""Shared fixtures. All credentials here are invented."""

from pathlib import Path

import pytest
from flask import Flask
from flask.testing import FlaskClient
from werkzeug.security import generate_password_hash

from main import create_app
from setup.config import Config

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
    app = create_app(config)
    app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)
    return app


@pytest.fixture
def csrf_app(config: Config) -> Flask:
    app = create_app(config)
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
