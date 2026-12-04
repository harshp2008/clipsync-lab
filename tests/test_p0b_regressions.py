"""Regressions: the election/link deadlock, late reconnects, and taken ports.

Only port 0, ``tests.ports.free_port`` and dummy listeners are used, never the
real default ports. No clipboard is touched.
"""

from __future__ import annotations

import logging
import errno
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Callable

import pytest

from clipsync import daemon, relay_cli
from meshcore import link as link_module
from meshcore.addressing import PortInUseError, describe_port_holder
from meshcore.config import MeshConfig, PeerConfig
from meshcore.discovery import create_udp_socket
from meshcore.election import Election
from meshcore.hub import HubServer
from meshcore.link import Link
from meshcore.messages import Hello
from meshcore.node import Node
from tests.ports import free_port

REPO_ROOT = Path(__file__).resolve().parents[1]
TOKEN = "p0b-regression-token"


def wait_until(predicate: Callable[[], bool], timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return bool(predicate())


def finishes_within(seconds: float, target: Callable[[], None]) -> bool:
    thread = threading.Thread(target=target, daemon=True)
    thread.start()
    thread.join(seconds)
    return not thread.is_alive()


# -- the deadlock ------------------------------------------------------------


def test_set_devices_does_not_wait_for_a_probe_in_flight() -> None:
    """A roster arriving on a link thread must not block on a running election."""
    updated_during_probe: list[bool] = []

    def ping(_device_id: str, _timeout: float) -> bool:
        updated_during_probe.append(
            finishes_within(2.0, lambda: election.set_devices([]))
        )
        return True

    election = Election(
        Hello(device_id="me", name="me"),
        [Hello(device_id="other", name="other", perm=0)],
        ping=ping,
    )
    election.run_once()
    assert updated_during_probe and all(updated_during_probe)


def _member_of(hub: HubServer, state_dir: Path, **kwargs) -> Node:
    return Node(
        MeshConfig(
            device_id="member",
            name="member",
            token=TOKEN,
            bind="127.0.0.1",
            port=0,
            peers=(PeerConfig("alpha", "alpha", f"127.0.0.1:{hub.port}", perm=0),),
            heartbeat=60.0,  # cycles are driven by hand below
            debounce=0.0,
            probe_timeout=2.0,
            state_dir=str(state_dir),
        ),
        **kwargs,
    )


def test_roster_during_link_replacement_does_not_deadlock(tmp_path: Path) -> None:
    """The exact interleaving that hung the suite: probe replaces a link that is
    delivering a roster at that moment."""
    hub = HubServer(token=TOKEN, port=0, device_id="alpha", perm=0)
    hub.start()
    armed = threading.Event()
    in_roster = threading.Event()

    def probe(_url: str, _timeout: float) -> bool:
        if armed.is_set():
            armed.clear()
            hub._broadcast_roster("default")  # what any join or leave does
            assert in_roster.wait(2.0)
            node._link._connected = False  # the link has just dropped
        return True

    node = _member_of(hub, tmp_path, probe_url=probe)
    try:
        node.start()
        assert wait_until(lambda: node.hub_id == "alpha" and node.connected)

        link = node._link
        deliver = link._on_roster

        def slow_roster(roster):
            in_roster.set()
            time.sleep(0.2)  # let the probe start closing this link
            deliver(roster)

        link.set_on_roster(slow_roster)
        armed.set()

        started = time.monotonic()
        assert finishes_within(15.0, node._election.run_once)
        # Well under the join bound: it must not merely be rescued by the bound.
        assert time.monotonic() - started < link_module.CLOSE_JOIN_TIMEOUT_S - 1
        assert not link._connected
        assert wait_until(lambda: node.connected)
    finally:
        assert finishes_within(15.0, node.stop)
        hub.stop()


def test_link_close_is_bounded_when_a_callback_never_returns(monkeypatch) -> None:
    monkeypatch.setattr(link_module, "CLOSE_JOIN_TIMEOUT_S", 0.3)
    release = threading.Event()
    stuck = threading.Event()

    def stuck_roster(_roster) -> None:
        stuck.set()
        release.wait(10.0)

    hub = HubServer(token=TOKEN, port=0)
    hub.start()
    link = Link(
        f"ws://127.0.0.1:{hub.port}/",
        TOKEN,
        hello=Hello(device_id="c", name="c"),
        on_roster=stuck_roster,
    )
    try:
        link.connect()
        assert stuck.wait(3.0)
        worker = link._thread
        assert finishes_within(3.0, link.close)
        release.set()
        worker.join(5.0)
        assert not worker.is_alive(), "the abandoned worker must still exit"
    finally:
        release.set()
        link.close()
        hub.stop()


def test_link_can_be_closed_from_its_own_callback() -> None:
    errors: list[BaseException] = []
    closed = threading.Event()

    def close_self(_roster) -> None:
        try:
            link.close()
        except BaseException as exc:  # noqa: BLE001 - recorded for the assert
            errors.append(exc)
        closed.set()

    hub = HubServer(token=TOKEN, port=0)
    hub.start()
    link = Link(
        f"ws://127.0.0.1:{hub.port}/",
        TOKEN,
        hello=Hello(device_id="c", name="c"),
        on_roster=close_self,
    )
    try:
        link.connect()
        assert closed.wait(5.0)
        assert errors == []
        assert not link.connected
    finally:
        link.close()
        hub.stop()


def test_election_finishing_during_stop_does_not_reconnect(tmp_path: Path) -> None:
    hub = HubServer(token=TOKEN, port=0, device_id="alpha", perm=0)
    hub.start()
    armed = threading.Event()
    probing = threading.Event()
    release = threading.Event()

    def probe(_url: str, _timeout: float) -> bool:
        if armed.is_set():
            probing.set()
            release.wait(5.0)
        return True

    node = _member_of(hub, tmp_path, probe_url=probe)
    try:
        node.start()
        assert wait_until(lambda: node.connected)
        election = node._election
        armed.set()
        cycle = threading.Thread(target=election.run_once, daemon=True)
        cycle.start()
        assert probing.wait(3.0)
        assert finishes_within(5.0, node.stop)
        release.set()  # the late probe now succeeds and wants a link
        cycle.join(5.0)
        assert not cycle.is_alive()
        assert node._link is None
        assert node.connection_url is None
    finally:
        release.set()
        node.stop()
        hub.stop()


# -- taken ports -------------------------------------------------------------


@pytest.fixture
def taken_tcp():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen()
    yield sock.getsockname()[1]
    sock.close()


@pytest.fixture
def taken_udp():
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("0.0.0.0", 0))
    yield sock.getsockname()[1]
    sock.close()


def assert_one_line_port_error(text: str, port: int, proto: str) -> None:
    assert f"port {port}/{proto}" in text
    assert "already in use" in text
    assert "Traceback" not in text
    assert len(text.strip().splitlines()) == 1


def test_hub_names_the_taken_port_and_its_holder(taken_tcp: int) -> None:
    with pytest.raises(PortInUseError) as caught:
        HubServer(token=TOKEN, port=taken_tcp).start()
    assert caught.value.errno == errno.EADDRINUSE
    assert_one_line_port_error(str(caught.value), taken_tcp, "tcp")
    assert f"(pid {os.getpid()})" in str(caught.value)


def test_udp_holder_is_named_too(taken_udp: int) -> None:
    with pytest.raises(PortInUseError) as caught:
        create_udp_socket(taken_udp)
    assert_one_line_port_error(str(caught.value), taken_udp, "udp")
    assert "discovery_port" in str(caught.value)
    assert f"(pid {os.getpid()})" in str(caught.value)


def test_holder_of_another_user_is_reported_by_user(tmp_path: Path) -> None:
    """With no readable fd (someone else's process) the owner still shows."""
    (tmp_path / "net").mkdir()
    (tmp_path / "net" / "tcp").write_text(
        "header\n"
        "   0: 0100007F:223D 00000000:0000 0A 00000000:00000000 00:00000000 "
        "00000000     0        0 4242 1 0000000000000000 100 0 0 10 0\n"
    )
    assert describe_port_holder(8765, proc_root=str(tmp_path)) == "a process of user root"
    assert describe_port_holder(9, proc_root=str(tmp_path)) is None


def _node_config(tmp_path: Path, **overrides) -> MeshConfig:
    values = dict(
        device_id="solo",
        name="solo",
        token=TOKEN,
        bind="127.0.0.1",
        port=0,
        state_dir=str(tmp_path / "state"),
    )
    values.update(overrides)
    return MeshConfig(**values)


def test_node_with_a_taken_hub_port_fails_and_can_start_later(tmp_path: Path) -> None:
    holder = socket.socket()
    port = free_port()
    holder.bind(("127.0.0.1", port))
    holder.listen()
    node = Node(_node_config(tmp_path, port=port))
    try:
        with pytest.raises(PortInUseError):
            node.start()
        assert not node.is_hub
        with pytest.raises(PortInUseError):
            node.start()  # not a silent no-op after the first failure
        holder.close()
        node.start()
        assert wait_until(lambda: node.is_hub)
    finally:
        holder.close()
        node.stop()


def test_node_with_a_taken_discovery_port_runs_without_discovery(
    tmp_path: Path, taken_udp: int
) -> None:
    port = free_port()
    node = Node(
        _node_config(tmp_path, port=port, discovery=True, discovery_port=taken_udp)
    )
    # Own handler: caplog misses it when an earlier test reconfigured logging.
    messages: list[str] = []
    handler = logging.Handler()
    handler.emit = lambda record: messages.append(record.getMessage())
    logging.getLogger("meshcore.node").addHandler(handler)
    try:
        node.start()
        assert wait_until(lambda: node.is_hub)
        assert node.discovery is None
        with socket.create_connection(("127.0.0.1", port), timeout=2):
            pass
    finally:
        logging.getLogger("meshcore.node").removeHandler(handler)
        node.stop()
    warnings = [m for m in messages if "LAN discovery is off" in m]
    assert len(warnings) == 1, messages
    assert_one_line_port_error(warnings[0], taken_udp, "udp")


def _write(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


@pytest.mark.parametrize("extra_args", [[], ["--once"]], ids=["run", "once"])
def test_member_daemon_exits_3_with_one_line(
    tmp_path: Path, taken_tcp: int, extra_args: list[str]
) -> None:
    config = _write(
        tmp_path / "member.toml",
        'device_id = "laptop"\n'
        f'token = "{TOKEN}"\n'
        'bind = "127.0.0.1"\n'
        f"port = {taken_tcp}\n"
        f'state_dir = "{tmp_path / "state"}"\n'
        'clipboard_backend = "file"\n'
        f'clipboard_file = "{tmp_path / "clip.txt"}"\n'
        "[[peers]]\n"
        'device_id = "phone"\n'
        'name = "Phone"\n'
        'address = "127.0.0.1:9"\n',
    )
    result = subprocess.run(
        [sys.executable, "-m", "clipsync.daemon", "--config", str(config), *extra_args],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 3, result.stderr
    assert "Traceback" not in result.stderr
    lines = [line for line in result.stderr.splitlines() if "already in use" in line]
    assert len(lines) == 1, result.stderr
    assert_one_line_port_error(lines[0], taken_tcp, "tcp")


def test_relay_daemon_exits_3_with_one_line(tmp_path: Path, taken_tcp: int) -> None:
    config = _write(
        tmp_path / "relay.toml",
        'device_id = "relay"\n'
        'role = "relay"\n'
        'bind = "127.0.0.1"\n'
        f"port = {taken_tcp}\n"
        f'token = "{TOKEN}"\n'
        f'state_dir = "{tmp_path / "state"}"\n'
        "[[serve_groups]]\n"
        'id = "g"\n'
        'token = "group-token"\n',
    )
    result = subprocess.run(
        [sys.executable, "-m", "clipsync.daemon", "--config", str(config)],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 3, result.stderr
    assert "Traceback" not in result.stderr
    lines = [line for line in result.stderr.splitlines() if "already in use" in line]
    assert len(lines) == 1, result.stderr


def test_relay_cli_reports_one_line(capsys, taken_tcp: int) -> None:
    config = relay_cli.RelayConfig(token=TOKEN, port=taken_tcp)
    assert relay_cli.run_relay(config) == 3
    assert_one_line_port_error(capsys.readouterr().err, taken_tcp, "tcp")


def test_lan_check_reports_one_line(taken_udp: int) -> None:
    result = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "scripts" / "lan_check.py"),
            "listen",
            "--group", "g",
            "--token", TOKEN,
            "--port", str(taken_udp),
            "--duration", "0.2",
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 1
    assert_one_line_port_error(result.stderr, taken_udp, "udp")
