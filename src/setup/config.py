"""Configuration from PORTFOLIO_* environment variables.

Run ``python -m setup.config`` (from ``src/``) to turn a password into the value
for ``PORTFOLIO_ADMIN_PASSWORD_HASH``.
"""

from __future__ import annotations

import datetime as dt
import getpass
import re
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo

from werkzeug.security import check_password_hash, generate_password_hash

DEFAULT_PORT = 7171
DEFAULT_DATA_DIR = "./data"
DEFAULT_TIMEZONE = "Asia/Singapore"
DEFAULT_JOB_TIME = dt.time(0, 5)

FeedName = Literal["yahoo", "off"]
_CLOCK_TIME = re.compile(r"([01][0-9]|2[0-3]):([0-5][0-9])")

# method "scrypt:N:r:p", a salt, then 64 bytes in hex.
_SCRYPT_HASH = re.compile(r"scrypt:[0-9]+:[0-9]+:[0-9]+\$[^$]+\$[0-9a-f]{128}")

_TRUE = frozenset({"1", "true", "yes", "on"})
_FALSE = frozenset({"0", "false", "no", "off"})


class ConfigError(ValueError):
    """A PORTFOLIO_* variable is missing or unusable."""


def _required(env: Mapping[str, str], name: str) -> str:
    value = env.get(name, "").strip()
    if not value:
        raise ConfigError(f"{name} is not set")
    return value


def _flag(env: Mapping[str, str], name: str) -> bool:
    value = env.get(name, "").strip().lower()
    if not value or value in _FALSE:
        return False
    if value in _TRUE:
        return True
    raise ConfigError(f"{name} must be true or false")


def _check_hash_is_usable(password_hash: str) -> None:
    """Fail at startup rather than with an error at every login."""
    try:
        check_password_hash(password_hash, "x")
    except Exception as error:
        raise ConfigError(
            "PORTFOLIO_ADMIN_PASSWORD_HASH cannot be used to check a password "
            f"({error}); make a new one with: python -m setup.config"
        ) from error


def _port(env: Mapping[str, str]) -> int:
    text = env.get("PORTFOLIO_PORT", "").strip()
    if not text:
        return DEFAULT_PORT
    if not (text.isascii() and text.isdigit() and 0 < int(text) < 65536):
        raise ConfigError("PORTFOLIO_PORT must be a port number from 1 to 65535")
    return int(text)


def _timezone(env: Mapping[str, str]) -> ZoneInfo:
    name = env.get("PORTFOLIO_TIMEZONE", "").strip() or DEFAULT_TIMEZONE
    try:
        return ZoneInfo(name)
    # Unknown, not a relative path, or the name of a folder of zones.
    except (KeyError, ValueError, OSError) as error:
        raise ConfigError(
            "PORTFOLIO_TIMEZONE must be an IANA time zone name, "
            f"such as {DEFAULT_TIMEZONE}"
        ) from error


def _feed(env: Mapping[str, str]) -> FeedName:
    name = env.get("PORTFOLIO_FEED", "").strip().lower() or "yahoo"
    if name == "yahoo":
        return "yahoo"
    if name == "off":
        return "off"
    raise ConfigError("PORTFOLIO_FEED must be yahoo or off")


def _job_time(env: Mapping[str, str]) -> dt.time:
    text = env.get("PORTFOLIO_DAILY_JOB_TIME", "").strip()
    if not text:
        return DEFAULT_JOB_TIME
    found = _CLOCK_TIME.fullmatch(text)
    if not found:
        raise ConfigError(
            "PORTFOLIO_DAILY_JOB_TIME must be a time of day such as 00:05"
        )
    return dt.time(int(found[1]), int(found[2]))


@dataclass(frozen=True)
class Config:
    admin_username: str
    admin_password_hash: str
    secret_key: str
    allow_remote: bool
    secure_cookies: bool
    data_dir: Path
    port: int
    demo: bool
    timezone: ZoneInfo = ZoneInfo(DEFAULT_TIMEZONE)
    feed: FeedName = "yahoo"
    daily_job_time: dt.time = DEFAULT_JOB_TIME  # in ``timezone``

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> Config:
        secret_key = _required(env, "PORTFOLIO_SECRET_KEY")
        username = _required(env, "PORTFOLIO_ADMIN_USERNAME")
        password_hash = _required(env, "PORTFOLIO_ADMIN_PASSWORD_HASH")
        # Catches a plain password, or a hash that was cut short or whose "$" a
        # shell or compose file has expanded; each would just fail every login.
        if not _SCRYPT_HASH.fullmatch(password_hash):
            raise ConfigError(
                "PORTFOLIO_ADMIN_PASSWORD_HASH is not a werkzeug scrypt hash; "
                "make one with: python -m setup.config"
            )
        _check_hash_is_usable(password_hash)
        return cls(
            admin_username=username,
            admin_password_hash=password_hash,
            secret_key=secret_key,
            allow_remote=_flag(env, "PORTFOLIO_ALLOW_REMOTE"),
            secure_cookies=_flag(env, "PORTFOLIO_SECURE_COOKIES"),
            data_dir=Path(
                env.get("PORTFOLIO_DATA_DIR", "").strip() or DEFAULT_DATA_DIR
            ),
            port=_port(env),
            demo=_flag(env, "PORTFOLIO_DEMO"),
            timezone=_timezone(env),
            feed=_feed(env),
            daily_job_time=_job_time(env),
        )


def main() -> int:
    """Prompt for a password and print its scrypt hash."""
    password = getpass.getpass("Password to hash: ")
    if not password:
        print("Password must not be empty.", file=sys.stderr)
        return 1
    if getpass.getpass("Repeat password: ") != password:
        print("Passwords do not match.", file=sys.stderr)
        return 1
    print(generate_password_hash(password, method="scrypt"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
