"""Acceptance tests for phase 2a integration: clipsync on meshcore (A8-A10).

Contract: ``docs/design/coordination-v2.md`` sections 0, 3, 4, 6, 10, 13 and
``docs/design/meshcore-phase2a.md``.

A8-A9 are integration tests: real clipsync daemons (`FakeClipboard`, never the
real clipboard) on in-process meshcore Nodes over loopback. A10 is the dependency
gate.

2026-12-25 (B6): the single-relay mode and its wrappers were removed, and with them the
A9 old-config case and the A10 thin-wrapper case.  A8 uses the adapter the daemon uses.

Owner: orchestrator (written and committed before the implementation job; do not
edit during it).
"""

from __future__ import annotations

import ast
import socket
import sys
import time
from pathlib import Path

import pytest

from clipsync.clipboard import FakeClipboard
from clipsync.config import DaemonConfig, load_config
from clipsync.daemon import ClipboardDaemon, main as daemon_main
from clipsync.protocol import decode_frame, text_payload
from clipsync.state_transport import MeshStateTransport
from meshcore.config import MeshConfig, PeerConfig, RelayConfig
from meshcore.hub import HubServer
from meshcore.node import Node
from tests.ports import free_port

REPO_ROOT = Path(__file__).resolve().parents[2]
TOKEN = "phase2a-clipsync-token"

HEARTBEAT = 0.02
MISSED_PONGS = 2
PROBE_TIMEOUT = 0.05
RECONNECT_DELAY = 0.02
CONNECT_TIMEOUT = 1.0


# -- helpers ----------------------------------------------------------------


def wait_until(predicate, timeout: float = 8.0, interval: float = 0.01) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return bool(predicate())


def build_mesh_nodes(
    count: int, *, debounce: float = 0.2, bind: str = "127.0.0.1"
) -> tuple[list[Node], list[int]]:
    ids = [f"n{i}" for i in range(count)]
    ports = [free_port() for _ in range(count)]
    nodes: list[Node] = []
    for i, device_id in enumerate(ids):
        peers = tuple(
            PeerConfig(
                device_id=other,
                name=other.upper(),
                address=f"127.0.0.1:{ports[j]}",
                perm=j,
            )
            for j, other in enumerate(ids)
            if j != i
        )
        config = MeshConfig(
            device_id=device_id,
            name=device_id.upper(),
            token=TOKEN,
            perm=i,
            bind=bind,
            port=ports[i],
            peers=peers,
            heartbeat=HEARTBEAT,
            missed_pongs=MISSED_PONGS,
            probe_timeout=PROBE_TIMEOUT,
            debounce=debounce,
            reconnect_delay=RECONNECT_DELAY,
            connect_timeout=CONNECT_TIMEOUT,
        )
        nodes.append(Node(config))
    return nodes, ports


def stop_nodes(nodes: list[Node]) -> None:
    for node in nodes:
        try:
            node.stop()
        except Exception:  # noqa: BLE001 - cleanup must not mask assertions
            pass


def pump_until(daemons: list[ClipboardDaemon], predicate, timeout: float = 8.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        for daemon in daemons:
            daemon.poll_once()
        if predicate():
            return True
        time.sleep(0.01)
    return bool(predicate())


# -- A8: three clipsync daemons on meshcore --------------------------------


def test_a8_three_clipsync_daemons_sync_and_survive_failover() -> None:
    nodes, _ports = build_mesh_nodes(3)
    clips = [FakeClipboard() for _ in nodes]
    daemons: list[ClipboardDaemon] = []
    try:
        for node, clip in zip(nodes, clips):
            daemons.append(
                ClipboardDaemon(
                    DaemonConfig(device_id=node.device_id, token=TOKEN),
                    clipboard=clip,
                    transport=MeshStateTransport(node),
                )
            )
        for daemon in daemons:
            daemon.connect()
        assert wait_until(lambda: all(n.hub_id == "n0" for n in nodes)), [
            n.hub_id for n in nodes
        ]

        clips[2].set_payload(text_payload("copied on n2"))
        assert pump_until(
            daemons, lambda: clips[1].payload == text_payload("copied on n2")
        ), clips[1].payload
        assert clips[0].payload == text_payload("copied on n2")
        assert clips[1].writes == [text_payload("copied on n2")]

        # Hub failover: n0 goes away, n1 takes over, n2 reconnects, sync resumes.
        daemons[0].close()
        assert wait_until(
            lambda: nodes[1].hub_id == "n1" and nodes[2].hub_id == "n1"
        ), [n.hub_id for n in nodes]

        clips[2].set_payload(text_payload("copied after failover"))
        assert pump_until(
            daemons[1:],
            lambda: clips[1].payload == text_payload("copied after failover"),
        ), clips[1].payload
        assert clips[1].writes[-1] == text_payload("copied after failover")
    finally:
        for daemon in daemons:
            try:
                daemon.close()
            except Exception:  # noqa: BLE001
                pass
        stop_nodes(nodes)


# -- A9: the CLI on meshcore -------------------------------------------------


def test_a9_once_delivers_a_clip_through_a_relay(tmp_path: Path) -> None:
    """``--once`` against a ``[relay]`` config: the clip reaches another member."""
    with HubServer(token=TOKEN, port=0) as server:
        receiver = Node(
            MeshConfig(
                device_id="phone",
                name="Phone",
                token=TOKEN,
                will_hub=False,
                port=free_port(),
                relay=RelayConfig(f"127.0.0.1:{server.port}"),
                state_dir=str(tmp_path / "phone"),
                reconnect_delay=RECONNECT_DELAY,
            )
        )
        got: list[bytes] = []
        receiver.on_clip(lambda _key, _version, payload: got.append(payload))
        receiver.start()
        try:
            assert wait_until(lambda: receiver.connected)
            path = tmp_path / "once.toml"
            path.write_text(
                f'device_id = "laptop"\ntoken = "{TOKEN}"\nwill_hub = false\n'
                f'port = {free_port()}\nstate_dir = "{tmp_path / "laptop"}"\n'
                f'relay = {{address = "127.0.0.1:{server.port}"}}\n',
                encoding="utf-8",
            )
            clip = FakeClipboard(payload=text_payload("once still syncs"))
            rc = daemon_main(
                ["--config", str(path), "--once"],
                clipboard_factory=lambda _cfg: clip,
            )
            assert rc == 0
            assert wait_until(lambda: bool(got)), "--once exited without delivering the clip"
            assert decode_frame(got[-1]).payload == text_payload("once still syncs")
        finally:
            receiver.stop()


def test_a9_mesh_config_fields_load_and_map(tmp_path: Path) -> None:
    path = tmp_path / "mesh.toml"
    path.write_text(
        f'device_id = "n0"\n'
        f'name = "Laptop"\n'
        f'token = "{TOKEN}"\n'
        f'perm = 0\n'
        f'temp_rank = 3\n'
        f'will_hub = false\n'
        f'bind = "127.0.0.1"\n'
        f'port = 8765\n'
        f'[[peers]]\n'
        f'device_id = "n1"\n'
        f'name = "Phone"\n'
        f'address = "127.0.0.1:8766"\n'
        f'perm = 1\n'
        f'temp_rank = 4\n'
        f'will_hub = false\n',
        encoding="utf-8",
    )
    config = load_config(path)
    assert config.peers == (
        PeerConfig(
            device_id="n1",
            name="Phone",
            address="127.0.0.1:8766",
            perm=1,
            temp_rank=4,
            will_hub=False,
        ),
    )
    mesh = config.to_mesh_config()
    assert mesh.perm == 0
    assert mesh.temp_rank == 3
    assert mesh.will_hub is False
    assert mesh.bind == "127.0.0.1"
    assert mesh.port == 8765
    assert mesh.peers == config.peers


# -- A10: dependency rule and thin compatibility wrappers -------------------


def _import_roots(source: str, filename: str = "<test>") -> set[str]:
    tree = ast.parse(source, filename=filename)
    roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                roots.add(alias.name.split(".")[0])
        elif (
            isinstance(node, ast.ImportFrom)
            and node.level == 0
            and node.module is not None
        ):
            roots.add(node.module.split(".")[0])
    return roots


def test_a10_meshcore_never_imports_apps_and_core_is_stdlib_only() -> None:
    package_dir = REPO_ROOT / "meshcore"
    files = sorted(package_dir.rglob("*.py"))
    assert files

    app_packages = {
        path.name
        for path in REPO_ROOT.iterdir()
        if path.is_dir()
        and path.name != "meshcore"
        and (path / "__init__.py").is_file()
    }
    assert "clipsync" in app_packages

    stdlib = set(sys.stdlib_module_names)
    pure_core = {
        "__init__.py",
        "config.py",
        "coordination.py",
        "election.py",
        "messages.py",
        "node.py",
    }
    transport_adapters = {"hub.py", "link.py"}
    for path in files:
        roots = _import_roots(path.read_text(encoding="utf-8"), str(path))
        assert not (roots & app_packages), f"{path} imports an app package: {roots}"
        if path.name in transport_adapters:
            extra = roots - stdlib - {"meshcore", "websockets"}
            assert not extra, f"meshcore transport {path} imports {extra}"
        else:
            # Every other meshcore module (the named pure core and any helper) must
            # stay standard-library-only; node.py and election.py are in this group.
            extra = roots - stdlib - {"meshcore"}
            assert not extra, f"pure meshcore module {path} imports {extra}"
    assert {"config.py", "election.py", "messages.py", "node.py"} <= {p.name for p in files}
