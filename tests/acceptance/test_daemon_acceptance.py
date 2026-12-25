"""Acceptance tests for the clipsync laptop daemon (spec-first).

Contract: ``docs/design/interfaces.md`` § "daemon run — config, daemon loop, relay
command (2026-10-27)".

These tests are black-box against the public config/daemon/CLI API. They never touch
the real clipboard and never spawn ``wl-paste``/``wl-copy``: the Wayland backend is
only driven through a canned ``CommandRunner``. Network tests use a loopback hub on
an ephemeral port.

Written and committed before the implementation job.  2026-12-25 (B6): the
single-relay mode was removed; the cases that ran over it run over a meshcore hub
now, and the relay command and codec builder cases went with the code.
"""

from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
import tomllib
from dataclasses import replace
from pathlib import Path

import pytest

from clipsync.clipboard import FakeClipboard, WlClipboardBackend
from clipsync.daemon import (
    ClipboardDaemon,
    main as daemon_main,
)
from clipsync.protocol import decode_frame, image_payload, text_payload
from clipsync.state_transport import MeshStateTransport
from clipsync.transport import TransportError, make_pair
from cryptography.fernet import Fernet
from meshcore.config import MeshConfig, RelayConfig
from meshcore.hub import HubServer
from meshcore.node import Node
from tests.ports import free_port

REPO_ROOT = Path(__file__).resolve().parents[2]
TOKEN = "acceptance-daemon-token"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x11" * 96


# -- helpers ----------------------------------------------------------------


def wait_until(predicate, timeout: float = 5.0, interval: float = 0.01) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return bool(predicate())


def pump_until(a, b, predicate, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        a.poll_once()
        b.poll_once()
        if predicate():
            return True
        time.sleep(0.01)
    return bool(predicate())


def write_toml(dirpath: Path, **values) -> Path:
    """Write a minimal TOML config; ``None`` values are omitted."""
    lines: list[str] = []
    for key, value in values.items():
        if value is None:
            continue
        if isinstance(value, bool):
            encoded = "true" if value else "false"
        elif isinstance(value, (int, float)):
            encoded = repr(value)
        elif isinstance(value, dict):
            body = ", ".join(f"{k} = {json.dumps(v)}" for k, v in value.items())
            encoded = "{" + body + "}"
        else:
            encoded = json.dumps(str(value))
        lines.append(f"{key} = {encoded}")
    path = dirpath / "config.toml"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def base_values(**overrides) -> dict:
    values = {
        "device_id": "laptop",
        "relay": {"address": "127.0.0.1:9"},
        "token": TOKEN,
    }
    values.update(overrides)
    return values


def daemon_config(**overrides):
    from clipsync.config import DaemonConfig

    values = {
        "device_id": "laptop",
        "relay": RelayConfig("127.0.0.1:9"),
        "token": TOKEN,
    }
    values.update(overrides)
    return DaemonConfig(**values)


class CannedRunner:
    """Fake subprocess runner: returns canned (rc, stdout, stderr) and records calls."""

    def __init__(self, responses: list[tuple[int, bytes, bytes]]) -> None:
        self.responses = list(responses)
        self.calls: list[tuple[list[str], bytes | None]] = []

    def run(self, argv: list[str], stdin: bytes | None = None) -> tuple[int, bytes, bytes]:
        self.calls.append((list(argv), stdin))
        if not self.responses:
            raise AssertionError("unexpected extra command")
        return self.responses.pop(0)


# -- config loading ---------------------------------------------------------


def test_load_config_reads_all_values(tmp_path: Path) -> None:
    from clipsync.config import load_config

    key = Fernet.generate_key().decode("ascii")
    path = write_toml(
        tmp_path,
        **base_values(
            e2e_key=key,
            poll_interval=0.25,
            reconnect_delay=0.1,
            connect_timeout=2.5,
        ),
    )
    cfg = load_config(path)
    assert cfg == daemon_config(
        e2e_key=key,
        poll_interval=0.25,
        reconnect_delay=0.1,
        connect_timeout=2.5,
    )


def test_load_config_defaults_and_optional_e2e_key(tmp_path: Path) -> None:
    from clipsync.config import load_config

    cfg = load_config(write_toml(tmp_path, **base_values()))
    assert cfg.e2e_key is None
    assert cfg.poll_interval == 0.5
    assert cfg.reconnect_delay == 0.2
    assert cfg.connect_timeout == 5.0


def test_load_config_resolves_secret_files_relative_to_config(tmp_path: Path) -> None:
    from clipsync.config import load_config

    key = Fernet.generate_key().decode("ascii")
    (tmp_path / "token.txt").write_text(f"  {TOKEN}\n", encoding="utf-8")
    (tmp_path / "e2e.key").write_text(f"{key}\n", encoding="utf-8")
    path = write_toml(
        tmp_path,
        device_id="laptop",
        relay={"address": "relay.example.test:48765"},
        token_file="token.txt",
        e2e_key_file="e2e.key",
    )
    cfg = load_config(path)
    assert cfg.token == TOKEN
    assert cfg.e2e_key == key
    assert cfg.relay is not None and cfg.relay.address == "relay.example.test:48765"


def test_load_config_raises_config_error_for_bad_input(tmp_path: Path) -> None:
    from clipsync.config import ConfigError, load_config

    (tmp_path / "token.txt").write_text("file-token\n", encoding="utf-8")
    (tmp_path / "e2e.key").write_text(Fernet.generate_key().decode("ascii"), encoding="utf-8")

    cases: list[dict] = [
        {"device_id": None},  # missing
        {"device_id": ""},
        {"device_id": "x" * 129},
        {"relay": None},  # nobody to sync with
        {"relay": "127.0.0.1:9"},  # not a table
        {"relay": {"address": ""}},
        {"relay_url": "ws://127.0.0.1:9/"},  # the removed single-relay mode
        {"token": None},
        {"token": ""},
        {"token": "inline", "token_file": "token.txt"},
        {"e2e_key": "not-a-fernet-key"},
        {"e2e_key": "inline", "e2e_key_file": "e2e.key"},
        {"poll_interval": 0},
        {"poll_interval": -0.5},
        {"poll_interval": "fast"},
        {"reconnect_delay": 0},
        {"connect_timeout": 0},
        {"unknown_key": 1},
    ]
    for overrides in cases:
        path = write_toml(tmp_path, **base_values(**overrides))
        with pytest.raises(ConfigError):
            load_config(path)

    # Missing config file, invalid TOML and missing/empty secret files are errors too.
    with pytest.raises(ConfigError):
        load_config(tmp_path / "absent.toml")
    bad = tmp_path / "bad.toml"
    bad.write_text("this is = [not toml\n", encoding="utf-8")
    with pytest.raises(ConfigError):
        load_config(bad)
    with pytest.raises(ConfigError):
        load_config(write_toml(tmp_path, **base_values(token=None, token_file="missing.txt")))
    (tmp_path / "empty.txt").write_text("  \n", encoding="utf-8")
    with pytest.raises(ConfigError):
        load_config(write_toml(tmp_path, **base_values(token=None, token_file="empty.txt")))
    with pytest.raises(ConfigError):
        load_config(
            write_toml(
                tmp_path,
                **base_values(e2e_key=None, e2e_key_file="missing.key"),
            )
        )


def test_config_errors_do_not_echo_secrets(tmp_path: Path) -> None:
    from clipsync.config import ConfigError, load_config

    secret = "super-secret-token-value"
    path = write_toml(tmp_path, **base_values(token=secret, unexpected="x"))
    with pytest.raises(ConfigError) as excinfo:
        load_config(path)
    assert secret not in str(excinfo.value)


# -- daemon loop ------------------------------------------------------------


def mesh_config(hub: HubServer, state: Path, device_id: str, **overrides):
    values = {
        "device_id": device_id,
        "relay": RelayConfig(f"127.0.0.1:{hub.port}"),
        "will_hub": False,
        "port": free_port(),
        "state_dir": str(state / device_id),
        "reconnect_delay": 0.05,
    }
    values.update(overrides)
    return daemon_config(**values)


def mesh_daemon(config, clip: FakeClipboard) -> ClipboardDaemon:
    transport = MeshStateTransport(Node(config.to_mesh_config()))
    return ClipboardDaemon(config, clipboard=clip, transport=transport)


@pytest.mark.parametrize("key", [None, Fernet.generate_key().decode("ascii")], ids=["plain", "e2e"])
def test_daemon_syncs_text_and_images_over_a_hub(tmp_path: Path, key: str | None) -> None:
    with HubServer(token=TOKEN, port=0) as server:
        clip_a, clip_b = FakeClipboard(), FakeClipboard()
        da = mesh_daemon(mesh_config(server, tmp_path, "laptop", e2e_key=key), clip_a)
        db = mesh_daemon(mesh_config(server, tmp_path, "phone", e2e_key=key), clip_b)
        try:
            da.connect()
            db.connect()

            clip_a.set_payload(text_payload("hello from the daemon"))
            assert pump_until(
                da,
                db,
                lambda: clip_b.payload == text_payload("hello from the daemon"),
            )
            assert clip_b.writes == [text_payload("hello from the daemon")]
            assert clip_a.writes == []

            clip_b.set_payload(image_payload(PNG, "image/png"))
            assert pump_until(
                da,
                db,
                lambda: clip_a.payload == image_payload(PNG, "image/png"),
            )
            assert clip_a.payload is not None
            assert clip_a.payload.data == PNG
        finally:
            da.close()
            db.close()


def test_daemon_drives_wl_backend_with_canned_runner_only() -> None:
    # Advertise text only: choose_mime intentionally prefers images when both are
    # offered, so a mixed listing would take the image path (covered elsewhere).
    runner = CannedRunner(
        [
            (0, b"text/plain\n", b""),
            (0, "copied on the laptop".encode("utf-8"), b""),
        ]
    )
    backend = WlClipboardBackend(runner=runner)
    local, peer = make_pair()
    daemon = ClipboardDaemon(daemon_config(), clipboard=backend, transport=local)
    stats = daemon.poll_once()
    assert stats.sent == 1
    assert runner.calls[0][0] == ["wl-paste", "--list-types"]
    assert runner.calls[1][0] == ["wl-paste", "--no-newline", "--type", "text/plain"]
    assert all(argv[0] != "wl-copy" for argv, _stdin in runner.calls)
    frames = peer.recv()
    assert len(frames) == 1
    msg = decode_frame(frames[0])
    assert msg.origin == "laptop"
    assert msg.payload == text_payload("copied on the laptop")


def test_daemon_run_is_bounded_and_only_sleeps_between_polls() -> None:
    clip = FakeClipboard()
    local, _peer = make_pair()
    daemon = ClipboardDaemon(daemon_config(poll_interval=0.25), clipboard=clip, transport=local)
    sleeps: list[float] = []
    assert daemon.run(max_iterations=3, sleep=sleeps.append) == 3
    assert sleeps == [0.25, 0.25]

    assert daemon.run(max_iterations=0, sleep=sleeps.append) == 0
    assert sleeps == [0.25, 0.25]

    with pytest.raises(ValueError):
        daemon.run(max_iterations=-1)
    with pytest.raises(ValueError):
        daemon.run(max_iterations=True)


def test_daemon_run_stops_on_event() -> None:
    clip = FakeClipboard()
    local, _peer = make_pair()
    daemon = ClipboardDaemon(daemon_config(poll_interval=0.01), clipboard=clip, transport=local)
    stop = threading.Event()

    def sleeper(_delay: float) -> None:
        stop.set()

    assert daemon.run(stop_event=stop, sleep=sleeper) == 1
    assert stop.is_set()


# -- daemon CLI -------------------------------------------------------------


def test_daemon_main_once_prints_stats_and_sends(tmp_path: Path, capsys) -> None:
    with HubServer(token=TOKEN, port=0) as server:
        peer = Node(
            MeshConfig(
                device_id="phone",
                name="Phone",
                token=TOKEN,
                will_hub=False,
                port=free_port(),
                relay=RelayConfig(f"127.0.0.1:{server.port}"),
                state_dir=str(tmp_path / "phone"),
                reconnect_delay=0.05,
            )
        )
        frames: list[bytes] = []
        peer.on_clip(lambda _key, _version, payload: frames.append(payload))
        peer.start()
        try:
            assert wait_until(lambda: peer.connected)
            path = write_toml(
                tmp_path,
                **base_values(
                    relay={"address": f"127.0.0.1:{server.port}"},
                    will_hub=False,
                    port=free_port(),
                    state_dir=str(tmp_path / "laptop"),
                    poll_interval=0.01,
                ),
            )
            clip = FakeClipboard(payload=text_payload("from the cli"))
            rc = daemon_main(
                ["--config", str(path), "--once"],
                clipboard_factory=lambda _cfg: clip,
            )
            assert rc == 0
            out_lines = [line for line in capsys.readouterr().out.splitlines() if line.strip()]
            assert out_lines, "expected a JSON stats line on stdout"
            stats = json.loads(out_lines[-1])
            assert {"sent", "received", "applied", "queued"} <= set(stats)
            assert wait_until(lambda: bool(frames))
            assert len(frames) == 1
            assert decode_frame(frames[0]).payload == text_payload("from the cli")
        finally:
            peer.stop()


def test_daemon_main_missing_config_returns_2(tmp_path: Path, capsys) -> None:
    rc = daemon_main(
        ["--config", str(tmp_path / "absent.toml"), "--once"],
        clipboard_factory=lambda _cfg: FakeClipboard(),
    )
    assert rc == 2
    assert capsys.readouterr().err.strip()


class NeverConnects:
    connected = False

    def connect(self) -> None:
        raise TransportError("nothing there")

    def send(self, frame) -> None:
        raise TransportError("not connected")

    def recv(self) -> list[bytes]:
        return []

    def close(self) -> None:
        pass


def test_daemon_main_connect_failure_returns_1(tmp_path: Path, capsys) -> None:
    rc = daemon_main(
        ["--config", str(write_toml(tmp_path, **base_values())), "--once"],
        clipboard_factory=lambda _cfg: FakeClipboard(),
        transport_factory=lambda _cfg: NeverConnects(),
    )
    assert rc == 1
    assert capsys.readouterr().err.strip()


# -- packaging / entry points / docs ---------------------------------------


def test_pyproject_declares_console_scripts() -> None:
    data = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert data["project"]["scripts"] == {"clipsync": "clipsync.daemon:main"}


def test_module_entry_points_accept_help() -> None:
    proc = subprocess.run(
        [sys.executable, "-m", "clipsync.daemon", "--help"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    assert "usage:" in proc.stdout


def test_readme_quickstart_documents_both_commands() -> None:
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    assert "## Quickstart" in readme
    quickstart = readme.split("## Quickstart", 1)[1].split("\n## ", 1)[0]
    assert 'role = "relay"' in quickstart
    assert "[relay]" in quickstart
    assert "relay_url" not in quickstart
    assert "clipsync --config" in quickstart
    assert "--once" in quickstart
