"""The container, the CI workflow and the docs that go with them."""

import importlib.util
import json
import os
import re
import socket
import subprocess
import sys
import time
from pathlib import Path
from types import ModuleType
from typing import Any
from urllib.error import URLError
from urllib.request import urlopen

import pytest
from tests.conftest import PASSWORD_HASH

from importer.archive import MAX_BYTES
from main import INBUF_OVERFLOW

ROOT = Path(__file__).resolve().parents[1]


def read(name: str) -> str:
    return (ROOT / name).read_text("utf-8")


def container_command() -> list[str]:
    found = re.search(r"^CMD (\[.*\])$", read("Dockerfile"), re.MULTILINE)
    assert found
    command: list[str] = json.loads(found[1])
    return command


def test_dockerfile_uses_port_7171_only() -> None:
    dockerfile = read("Dockerfile")
    assert "EXPOSE 7171" in dockerfile
    assert "http://127.0.0.1:7171/healthz" in dockerfile
    assert "--port=7171" in container_command()
    assert "--host=0.0.0.0" in container_command()
    for name in ("Dockerfile", "docker/entrypoint.py"):
        assert "7070" not in read(name), name


def test_the_container_holds_an_upload_in_memory() -> None:
    assert f"--inbuf-overflow={INBUF_OVERFLOW}" in container_command()
    assert INBUF_OVERFLOW > MAX_BYTES


def test_dockerignore_excludes_data_and_env() -> None:
    ignored = set(read(".dockerignore").splitlines())
    assert {"data/", ".env*", "**/*.db", "**/*.db-wal", "**/*.xlsx", "**/*.csv"} <= (
        ignored
    )


@pytest.mark.parametrize(
    ("path", "ignored"),
    [
        (".env", True),
        (".env.local", True),
        (".env.production", True),
        ("src/.env.backup", True),
        (".env.example", False),
    ],
)
def test_git_ignores_env_files_but_the_example(path: str, ignored: bool) -> None:
    found = subprocess.run(  # noqa: S603 - a fixed command
        ["git", "check-ignore", "-q", "--no-index", path],  # noqa: S607
        cwd=ROOT,
    )
    assert (found.returncode == 0) is ignored


def test_the_image_leaves_env_files_out_but_the_example() -> None:
    lines = read(".dockerignore").splitlines()
    # A later line wins, so the exceptions come after what they except.
    for pattern, kept in ((".env*", "!.env.example"), ("**/.env*", "!**/.env.example")):
        assert lines.index(pattern) < lines.index(kept)


def test_repo_never_links_the_sheet() -> None:
    listed = subprocess.run(  # noqa: S603 - a fixed command
        ["git", "ls-files", "-z"],  # noqa: S607
        cwd=ROOT,
        capture_output=True,
        check=True,
    )
    # With the slash, as any link to a sheet has: the plan names the bare address.
    link = b"docs.google.com/spreadsheets/"
    linked = [
        name
        for name in listed.stdout.decode().split("\0")
        if name
        and (ROOT / name) != Path(__file__).resolve()
        and link in (ROOT / name).read_bytes().lower()
    ]
    assert linked == []


def test_ci_installs_its_own_browser() -> None:
    workflow = read(".github/workflows/ci.yml")
    assert "playwright install --with-deps chromium" in workflow
    assert "PLAYWRIGHT_CHROMIUM_PATH" not in workflow
    for command in ("ruff check", "ruff format --check", "mypy", "pytest"):
        assert command in workflow


def test_every_setting_is_documented() -> None:
    used = set(re.findall(r"PORTFOLIO_[A-Z_]+[A-Z]", read("src/setup/config.py")))
    documented = read("docs/configuration.md")
    assert used
    assert [name for name in sorted(used) if name not in documented] == []


# --- the command the image runs ----------------------------------------------


def settings(data_dir: Path) -> dict[str, str]:
    kept = {k: v for k, v in os.environ.items() if not k.startswith("PORTFOLIO_")}
    return kept | {
        "PYTHONPATH": str(ROOT / "src"),
        "PORTFOLIO_SECRET_KEY": "test-secret-key",
        "PORTFOLIO_ADMIN_USERNAME": "tester",
        "PORTFOLIO_ADMIN_PASSWORD_HASH": PASSWORD_HASH,
        "PORTFOLIO_ALLOW_REMOTE": "true",
        "PORTFOLIO_DATA_DIR": str(data_dir),
    }


def server(port: int, env: dict[str, str], cwd: Path) -> "subprocess.Popen[str]":
    """The Dockerfile's CMD, on another port."""
    name, *arguments = container_command()
    assert name == "waitress-serve"
    arguments = [a.replace("--port=7171", f"--port={port}") for a in arguments]
    return subprocess.Popen(  # noqa: S603 - the repository's own command
        [sys.executable, "-m", "waitress", *arguments],
        env=env,
        cwd=cwd,  # not the source: PYTHONPATH must be enough
        stderr=subprocess.PIPE,
        text=True,
    )


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port: int = probe.getsockname()[1]
    return port


def test_the_containers_command_serves_healthz(tmp_path: Path) -> None:
    port = free_port()
    process = server(port, settings(tmp_path / "data"), tmp_path)
    try:
        give_up = time.monotonic_ns() + 30_000_000_000
        while True:
            try:
                url = f"http://127.0.0.1:{port}/healthz"
                with urlopen(url, timeout=5) as response:  # noqa: S310
                    assert json.load(response) == {"status": "ok"}
                break
            except URLError:
                assert process.poll() is None, "the server stopped"
                assert time.monotonic_ns() < give_up, "the server did not answer"
                time.sleep(0.1)
        assert (tmp_path / "data" / "portfolio.db").exists()
    finally:
        process.terminate()
        process.communicate(timeout=10)


def test_the_containers_command_explains_a_missing_setting(tmp_path: Path) -> None:
    env = settings(tmp_path)
    del env["PORTFOLIO_SECRET_KEY"]
    process = server(free_port(), env, tmp_path)
    _, errors = process.communicate(timeout=30)
    assert process.returncode != 0
    assert "Configuration error: PORTFOLIO_SECRET_KEY is not set" in errors
    assert "Traceback" not in errors


# --- the entrypoint ----------------------------------------------------------


def load_entrypoint() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "entrypoint", ROOT / "docker" / "entrypoint.py"
    )
    assert spec
    assert spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


Calls = list[tuple[Any, ...]]


@pytest.fixture
def system(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Calls:
    """Root, with every change to the system noted instead of made."""
    calls: Calls = []
    for name in ("chown", "lchown", "setgroups", "setgid", "setuid", "execvp"):
        monkeypatch.setattr(
            os, name, lambda *args, _name=name: calls.append((_name, *args))
        )
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    monkeypatch.setenv("PORTFOLIO_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("PUID", raising=False)
    monkeypatch.delenv("PGID", raising=False)
    return calls


def test_root_hands_the_data_over_and_drops_to_the_app_user(
    system: Calls, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    data = tmp_path / "data"
    data.mkdir()
    (data / "portfolio.db").touch()
    monkeypatch.setenv("PUID", "1026")
    monkeypatch.setenv("PGID", "100")
    load_entrypoint().main(["serve", "--now"])
    assert system == [
        ("chown", str(data), 1026, 100),
        ("lchown", str(data / "portfolio.db"), 1026, 100),
        ("setgroups", []),
        ("setgid", 100),
        ("setuid", 1026),
        ("execvp", "serve", ["serve", "--now"]),
    ]


def test_ids_default_to_the_images_user(system: Calls) -> None:
    load_entrypoint().main(["serve"])
    assert ("setuid", 100) in system
    assert ("setgid", 101) in system


def test_data_already_owned_is_left_alone(system: Calls, tmp_path: Path) -> None:
    owner = tmp_path.stat()
    load_entrypoint().ensure_ownership(str(tmp_path), owner.st_uid, owner.st_gid)
    assert system == []


@pytest.mark.parametrize("value", ["me", "-1", "²"])
def test_an_id_that_is_not_a_number_stops_the_container(
    system: Calls, monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    monkeypatch.setenv("PUID", value)
    assert load_entrypoint().main(["serve"]) == 2
    assert system == []


def test_a_user_chosen_by_docker_runs_the_command_unchanged(
    system: Calls, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(os, "geteuid", lambda: 1000)
    load_entrypoint().main(["serve"])
    assert system == [("execvp", "serve", ["serve"])]
