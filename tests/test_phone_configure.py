"""B32: ``scripts/phone_configure.py`` must not put the token or key on a command line.

The phone's ``adbd`` writes the command of ``adb shell <command>`` to the system log, so
the secrets go over standard input.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
from cryptography.fernet import Fernet

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "phone_configure.py"
TOKEN = "b32-test-token-b32-test-token"


def test_secrets_go_to_adb_over_stdin_only(tmp_path: Path):
    key = Fernet.generate_key().decode("ascii")
    config = tmp_path / "member.toml"
    config.write_text(
        f'device_id = "laptop"\ngroup_id = "g"\ntoken = "{TOKEN}"\ne2e_key = "{key}"\n'
        'bind = "192.0.2.1"\nport = 48765\n'
        '[[peers]]\ndevice_id = "phone"\nname = "Phone"\naddress = "127.0.0.1:9"\n'
    )
    adb = tmp_path / "adb"
    adb.write_text(
        f"#!/bin/sh\nprintf '%s\\n' \"$@\" > '{tmp_path}/argv'\ncat > '{tmp_path}/stdin'\n"
    )
    adb.chmod(0o755)
    env = dict(os.environ, PATH=f"{tmp_path}{os.pathsep}{os.environ['PATH']}")

    done = subprocess.run(
        [sys.executable, str(SCRIPT), str(config), "--serial", "ABC"],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert done.returncode == 0, done.stderr
    argv = (tmp_path / "argv").read_text()
    sent = (tmp_path / "stdin").read_text()
    assert argv.split() == ["-s", "ABC", "shell"]
    for secret in (TOKEN, key):
        assert secret not in argv + done.stdout + done.stderr
        assert secret in sent
    assert sent.startswith("am start -n app.clipsync.android/.DebugConfigActivity ")


# -- --fallback-config: the box first, the laptop second ---------------------------


def _member(path: Path, *, bind: str, token: str = TOKEN, key: str, group: str = "g") -> Path:
    path.write_text(
        f'device_id = "x"\ngroup_id = "{group}"\ntoken = "{token}"\ne2e_key = "{key}"\n'
        f'bind = "{bind}"\nport = 48765\n'
        '[[peers]]\ndevice_id = "phone"\nname = "Phone"\naddress = "127.0.0.1:9"\n'
    )
    return path


def _run(tmp_path: Path, *extra: str):
    adb = tmp_path / "adb"
    adb.write_text(f"#!/bin/sh\ncat > '{tmp_path}/stdin'\n")
    adb.chmod(0o755)
    env = dict(os.environ, PATH=f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    return subprocess.run(
        [sys.executable, str(SCRIPT), *extra, "--serial", "ABC"],
        env=env, capture_output=True, text=True, timeout=60,
    )


def test_fallback_config_sends_the_box_first_and_the_laptop_second(tmp_path: Path):
    key = Fernet.generate_key().decode("ascii")
    box = _member(tmp_path / "box.toml", bind="192.0.2.10", key=key)
    laptop = _member(tmp_path / "laptop.toml", bind="192.0.2.20", key=key)
    done = _run(tmp_path, str(box), "--fallback-config", str(laptop))
    assert done.returncode == 0, done.stderr
    sent = (tmp_path / "stdin").read_text()
    assert "ws://192.0.2.10:48765/,ws://192.0.2.20:48765/" in sent
    assert "192.0.2.10:48765/ then ws://192.0.2.20:48765/" in done.stdout
    assert TOKEN not in done.stdout + done.stderr and key not in done.stdout + done.stderr


# -- B34: the hub's address is the [relay] one, not the member's own bind -----------


def _with_relay(path: Path, address: str) -> Path:
    path.write_text(path.read_text() + f'[relay]\naddress = "{address}"\ndevice_id = "relay"\n')
    return path


def test_a_member_config_sends_its_hub_not_its_own_address(tmp_path: Path):
    key = Fernet.generate_key().decode("ascii")
    laptop = _with_relay(
        _member(tmp_path / "laptop.toml", bind="192.0.2.20", key=key), "ws://192.0.2.10:48765/"
    )
    done = _run(tmp_path, str(laptop))
    assert done.returncode == 0, done.stderr
    sent = (tmp_path / "stdin").read_text()
    assert "ws://192.0.2.10:48765/" in sent
    assert "192.0.2.20" not in sent


def test_one_member_config_twice_gives_the_box_first_and_the_laptop_second(tmp_path: Path):
    key = Fernet.generate_key().decode("ascii")
    laptop = _with_relay(
        _member(tmp_path / "laptop.toml", bind="192.0.2.20", key=key), "192.0.2.10:48765"
    )
    done = _run(tmp_path, str(laptop), "--fallback-config", str(laptop))
    assert done.returncode == 0, done.stderr
    assert "ws://192.0.2.10:48765/,ws://192.0.2.20:48765/" in (tmp_path / "stdin").read_text()


@pytest.mark.parametrize(
    "bind,relay",
    [("127.0.0.1", None), ("0.0.0.0", None), ("192.0.2.20", "ws://127.0.0.1:48765/")],
    ids=["loopback-bind", "wildcard-bind", "loopback-relay"],
)
def test_a_hub_the_phone_cannot_reach_is_refused(tmp_path: Path, bind: str, relay: str | None):
    key = Fernet.generate_key().decode("ascii")
    config = _member(tmp_path / "c.toml", bind=bind, key=key)
    if relay:
        _with_relay(config, relay)
    done = _run(tmp_path, str(config))
    assert done.returncode == 2, done.stdout
    assert not (tmp_path / "stdin").exists()
    assert TOKEN not in done.stdout + done.stderr and key not in done.stdout + done.stderr


def test_fallback_config_with_the_same_address_is_not_repeated(tmp_path: Path):
    key = Fernet.generate_key().decode("ascii")
    one = _member(tmp_path / "a.toml", bind="192.0.2.10", key=key)
    two = _member(tmp_path / "b.toml", bind="192.0.2.10", key=key)
    assert _run(tmp_path, str(one), "--fallback-config", str(two)).returncode == 0
    sent = (tmp_path / "stdin").read_text()
    assert sent.count("ws://192.0.2.10:48765/") == 1


def test_fallback_config_is_refused_when_it_cannot_work(tmp_path: Path):
    key = Fernet.generate_key().decode("ascii")
    box = _member(tmp_path / "box.toml", bind="192.0.2.10", key=key)
    cases = {
        "wildcard": _member(tmp_path / "w.toml", bind="0.0.0.0", key=key),
        "loopback": _member(tmp_path / "l.toml", bind="127.0.0.1", key=key),
        "other group": _member(tmp_path / "g.toml", bind="192.0.2.20", key=key, group="other"),
        "other token": _member(tmp_path / "t.toml", bind="192.0.2.20", key=key, token="x" * 30),
        "other key": _member(tmp_path / "k.toml", bind="192.0.2.20", key=Fernet.generate_key().decode()),
    }
    for name, fallback in cases.items():
        done = _run(tmp_path, str(box), "--fallback-config", str(fallback))
        assert done.returncode == 2, name
        assert not (tmp_path / "stdin").exists(), f"{name}: adb must not be run"
        assert TOKEN not in done.stdout + done.stderr and key not in done.stdout + done.stderr
