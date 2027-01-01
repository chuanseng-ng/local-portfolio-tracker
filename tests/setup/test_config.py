import datetime as dt
from pathlib import Path

import pytest
from werkzeug.security import check_password_hash

from setup import config as config_module
from setup.config import Config, ConfigError

DIGEST = "0123abcd" * 16  # the 128 hex characters of a scrypt hash
HASH = f"scrypt:32768:8:1$salt${DIGEST}"


@pytest.fixture
def env() -> dict[str, str]:
    return {
        "PORTFOLIO_ADMIN_USERNAME": "a",
        "PORTFOLIO_ADMIN_PASSWORD_HASH": HASH,
        "PORTFOLIO_SECRET_KEY": "k",
    }


def test_from_env_requires_secret_key() -> None:
    with pytest.raises(ConfigError, match="PORTFOLIO_SECRET_KEY"):
        Config.from_env(
            {"PORTFOLIO_ADMIN_USERNAME": "a", "PORTFOLIO_ADMIN_PASSWORD_HASH": "x"}
        )


@pytest.mark.parametrize(
    "name", ["PORTFOLIO_ADMIN_USERNAME", "PORTFOLIO_ADMIN_PASSWORD_HASH"]
)
def test_from_env_names_the_missing_variable(env: dict[str, str], name: str) -> None:
    env[name] = "  "
    with pytest.raises(ConfigError, match=name):
        Config.from_env(env)


def test_port_defaults_to_7171(env: dict[str, str]) -> None:
    assert Config.from_env(env).port == 7171


def test_other_defaults(env: dict[str, str]) -> None:
    config = Config.from_env(env)
    assert config.data_dir == Path("data")
    assert not config.allow_remote
    assert not config.secure_cookies
    assert not config.demo


def test_overrides(env: dict[str, str]) -> None:
    env.update(
        PORTFOLIO_PORT="8123",
        PORTFOLIO_DATA_DIR="/app/data",
        PORTFOLIO_ALLOW_REMOTE="TRUE",
        PORTFOLIO_SECURE_COOKIES="1",
        PORTFOLIO_DEMO="yes",
    )
    config = Config.from_env(env)
    assert config.port == 8123
    assert config.data_dir == Path("/app/data")
    assert config.allow_remote
    assert config.secure_cookies
    assert config.demo


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("PORTFOLIO_PORT", "abc"),
        ("PORTFOLIO_PORT", "0"),
        ("PORTFOLIO_PORT", "70000"),
        ("PORTFOLIO_ALLOW_REMOTE", "maybe"),
        ("PORTFOLIO_ADMIN_PASSWORD_HASH", "plain-text-password"),
    ],
)
def test_from_env_rejects_bad_values(
    env: dict[str, str], name: str, value: str
) -> None:
    env[name] = value
    with pytest.raises(ConfigError, match=name):
        Config.from_env(env)


def test_feed_and_job_time_defaults(env: dict[str, str]) -> None:
    config = Config.from_env(env)
    assert config.feed == "yahoo"
    assert config.daily_job_time == dt.time(0, 5)


def test_feed_and_job_time_can_be_set(env: dict[str, str]) -> None:
    env.update(PORTFOLIO_FEED=" OFF ", PORTFOLIO_DAILY_JOB_TIME="23:45")
    config = Config.from_env(env)
    assert config.feed == "off"
    assert config.daily_job_time == dt.time(23, 45)


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("PORTFOLIO_FEED", "google"),
        ("PORTFOLIO_DAILY_JOB_TIME", "24:00"),
        ("PORTFOLIO_DAILY_JOB_TIME", "12:60"),
        ("PORTFOLIO_DAILY_JOB_TIME", "5"),
        ("PORTFOLIO_DAILY_JOB_TIME", "00:05:00"),
        ("PORTFOLIO_DAILY_JOB_TIME", "midnight"),
    ],
)
def test_from_env_rejects_bad_feed_settings(
    env: dict[str, str], name: str, value: str
) -> None:
    env[name] = value
    with pytest.raises(ConfigError, match=name):
        Config.from_env(env)


def test_cli_prints_a_scrypt_hash(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("getpass.getpass", lambda prompt: "hunter2-invented")
    assert config_module.main() == 0
    printed = capsys.readouterr().out.strip()
    assert printed.startswith("scrypt:")
    assert check_password_hash(printed, "hunter2-invented")


def test_cli_refuses_mismatched_passwords(monkeypatch: pytest.MonkeyPatch) -> None:
    answers = iter(["one", "two"])
    monkeypatch.setattr("getpass.getpass", lambda prompt: next(answers))
    assert config_module.main() == 1


@pytest.mark.parametrize(
    "value",
    [
        "scrypt:bogus$a$b",
        f"scrypt:3:8:1$salt${DIGEST}",  # well formed, but scrypt refuses n=3
        f"scrypt:32768:8$salt${DIGEST}",
        "scrypt:32768:8:1$salt$zz",
        "scrypt:32768:8:1$$",
        f"scrypt:32768:8:1$${DIGEST}",
        f"scrypt:32768:8:1$salt${DIGEST[:-1]}",
        f"scrypt:32768:8:1$salt${DIGEST[:-1]}g",
        f"scrypt:x:8:1$salt${DIGEST}",
    ],
)
def test_from_env_rejects_a_hash_that_cannot_be_checked(
    env: dict[str, str], value: str
) -> None:
    env["PORTFOLIO_ADMIN_PASSWORD_HASH"] = value
    with pytest.raises(ConfigError, match="PORTFOLIO_ADMIN_PASSWORD_HASH"):
        Config.from_env(env)
