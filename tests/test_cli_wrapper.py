"""``scripts/clipsync-cli``: the commands without installing the package."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from clipsync.control import ControlServer

WRAPPER = Path(__file__).resolve().parents[1] / "scripts" / "clipsync-cli"


@pytest.fixture
def linked(tmp_path: Path):
    """The wrapper as a user would put it on PATH, run from an unrelated directory."""
    link = tmp_path / "bin" / "clipsync"
    link.parent.mkdir()
    link.symlink_to(WRAPPER)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    # A module of the same name in the current directory must not be picked up.
    (elsewhere / "clipsync.py").write_text("raise SystemExit(99)\n")
    env = {
        "PATH": os.pathsep.join([str(Path(sys.executable).parent), "/usr/bin", "/bin"]),
        "HOME": str(tmp_path),
    }

    def run(*args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [str(link), *args], cwd=elsewhere, env=env, capture_output=True, timeout=30
        )

    return run


def test_the_wrapper_is_executable():
    assert os.access(WRAPPER, os.X_OK)


def test_no_daemon_exits_2(linked, tmp_path: Path):
    done = linked("ignore-next", "--socket", str(tmp_path / "no.sock"))
    assert done.returncode == 2, done.stderr
    assert b"daemon not running" in done.stderr


def test_ignore_next_reaches_a_running_control_socket(linked, tmp_path: Path):
    asked: list[str] = []
    server = ControlServer(tmp_path / "c.sock", lambda command: (asked.append(command), (0, "armed"))[1])
    server.start()
    try:
        done = linked("ignore-next", "--socket", str(tmp_path / "c.sock"))
    finally:
        server.close()
    assert done.returncode == 0, done.stderr
    assert asked == ["ignore-next"]
