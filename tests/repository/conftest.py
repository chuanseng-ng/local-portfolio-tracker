"""A migrated, empty database. All data in these tests is invented."""

import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from setup.db import connect, migrate


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    return tmp_path / "portfolio.db"


@pytest.fixture
def conn(db_path: Path) -> Iterator[sqlite3.Connection]:
    connection = connect(db_path)
    migrate(connection)
    yield connection
    connection.close()
