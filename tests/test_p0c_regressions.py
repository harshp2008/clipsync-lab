"""Regressions for P0c: SIGTERM during startup, and the deploy restart policy."""

from __future__ import annotations

import configparser
from pathlib import Path
import subprocess
import sys

import pytest

from clipsync.daemon import EXIT_PORT_IN_USE
from tests.ports import free_port

REPO_ROOT = Path(__file__).resolve().parents[1]

# Sends SIGTERM to itself at an exact point: when ``module`` is first imported.
_SHIM = """
import os, runpy, signal, sys

class Hook:
    def find_spec(self, name, path=None, target=None):
        if name == self.module:
            self.module = None
            os.kill(os.getpid(), signal.SIGTERM)
        return None

hook = Hook()
hook.module = sys.argv[1]
sys.meta_path.insert(0, hook)
sys.path.insert(0, os.getcwd())

sys.argv = ["clipsync", "--config", *sys.argv[2:]]
runpy.run_module("clipsync.daemon", run_name="__main__", alter_sys=True)
"""


def _config(tmp_path: Path, role: str) -> Path:
    path = tmp_path / "config.toml"
    head = (
        f'device_id = "laptop"\ntoken = "t"\nbind = "127.0.0.1"\n'
        f'port = {free_port()}\nstate_dir = "{tmp_path / "state"}"\n'
    )
    if role == "relay":
        body = 'role = "relay"\n[[serve_groups]]\nid = "g"\ntoken = "group-token"\n'
    else:
        body = (
            'clipboard_backend = "file"\n'
            f'clipboard_file = "{tmp_path / "clip.txt"}"\n'
            '[[peers]]\ndevice_id = "phone"\nname = "Phone"\n'
            f'address = "127.0.0.1:{free_port()}"\n'
        )
    path.write_text(head + body, encoding="utf-8")
    return path


@pytest.mark.parametrize(
    "role, module, extra",
    [
        ("member", "meshcore.addressing", []),  # still importing
        ("member", "meshcore.node", []),  # building the node
        ("member", "meshcore.addressing", ["--once"]),
        ("relay", "meshcore.node", []),  # before the relay starts
    ],
    ids=["imports", "building", "once", "relay"],
)
def test_sigterm_during_startup_exits_cleanly(
    tmp_path: Path, role: str, module: str, extra: list[str]
) -> None:
    result = subprocess.run(
        [sys.executable, "-c", _SHIM, module, str(_config(tmp_path, role)), *extra],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert "Traceback" not in result.stderr


@pytest.mark.parametrize("unit", ["clipsync-relay.service", "clipsync-member.service"])
def test_units_bound_restarts_and_skip_a_taken_port(unit: str) -> None:
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    parser.read(REPO_ROOT / "deploy" / unit, encoding="utf-8")
    prevented = parser["Service"]["RestartPreventExitStatus"].split()
    assert str(EXIT_PORT_IN_USE) in prevented
    if unit == "clipsync-member.service":
        assert "2" in prevented  # a configuration error cannot be retried away
    assert parser["Service"]["Restart"] == "on-failure"
    burst = parser["Unit"].getint("StartLimitBurst")
    interval = int(parser["Unit"]["StartLimitIntervalSec"])
    delay = int(parser["Service"]["RestartSec"].removesuffix("s"))
    # The limit only trips if the whole burst fits inside the interval.
    assert burst * (delay + 30) <= interval
