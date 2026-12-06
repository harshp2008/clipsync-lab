"""The control socket's status, rules, pause and subscribe commands (Part A.3, B.5)."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from clipsync.clipboard import FakeClipboard
from clipsync.config import DaemonConfig
from clipsync.control import COMMANDS, ControlServer, request, run_cli
from clipsync.daemon import ClipboardDaemon
from clipsync.rules import Rules
from clipsync.status import StatusFeed


class _Idle:
    connected = True

    def connect(self) -> None:
        pass

    def close(self) -> None:
        pass

    def send(self, frame) -> None:
        pass

    def recv(self) -> list[bytes]:
        return []


@pytest.fixture()
def served(tmp_path: Path):
    daemon = ClipboardDaemon(
        DaemonConfig(device_id="laptop", token="t" * 32, name="Laptop"),
        clipboard=FakeClipboard(),
        transport=_Idle(),
        rules=Rules(tmp_path / "rules.json"),
    )
    path = tmp_path / "run" / "control.sock"
    server = ControlServer(path, daemon.handle_control, daemon.open_subscription)
    server.start()
    try:
        yield daemon, server, path
    finally:
        server.close()


def test_the_old_commands_are_still_there() -> None:
    assert {"ignore-next", "send"} <= set(COMMANDS)
    assert {"status", "subscribe", "rules", "pause"} <= set(COMMANDS)


def test_status_is_one_json_line(served) -> None:
    _, _, path = served
    code, message = request("status", path)
    assert code == 0
    snapshot = json.loads(message)
    assert snapshot["event"] == "snapshot" and snapshot["v"] == 1
    assert snapshot["you"]["id"] == "laptop" and snapshot["paused"] is False
    assert snapshot["rules"] == {"paused": False, "send_to": {}, "receive_from": {}}
    assert "\n" not in message


def test_a_reply_longer_than_a_request_line_arrives_whole(tmp_path: Path) -> None:
    big = "x" * 20000
    server = ControlServer(tmp_path / "c.sock", lambda line: (0, big))
    server.start()
    try:
        assert request("status", tmp_path / "c.sock") == (0, big)
    finally:
        server.close()


def test_rules_and_pause_commands(served) -> None:
    daemon, _, path = served
    code, text = request("rules get", path)
    assert code == 0 and json.loads(text) == {"paused": False, "send_to": {}, "receive_from": {}}
    assert request("rules set send phone off", path) == (0, "changed")
    assert request("rules set send phone off", path) == (0, "unchanged")
    assert request("rules set receive tablet off", path) == (0, "changed")
    assert request("rules set send_to tablet off", path) == (0, "changed")  # the long names work too
    assert not daemon.rules.send_allowed("phone") and not daemon.rules.receive_allowed("tablet")
    snapshot = json.loads(request("status", path)[1])
    devices_rules = snapshot["rules"]
    assert devices_rules["send_to"] == {"phone": False, "tablet": False}
    assert request("rules set send phone on", path) == (0, "changed")
    for bad in ("rules", "rules set", "rules set sideways phone off", "rules set send phone maybe",
                "rules set send " + "x" * 200 + " off", "rules nonsense"):
        assert request(bad, path)[0] == 4, bad

    assert request("pause status", path) == (0, "running")
    assert request("pause on", path) == (0, "paused")
    assert daemon.rules.paused
    assert request("pause status", path) == (0, "paused")
    assert request("send", path)[0] == 4, "an explicit send is refused while paused"
    assert request("pause off", path) == (0, "running")
    assert request("pause maybe", path)[0] == 4


def _lines(conn: socket.socket, timeout: float = 5.0):
    conn.settimeout(timeout)
    reader = conn.makefile("r", encoding="utf-8")
    for line in reader:
        yield json.loads(line)


def test_subscribe_streams_a_snapshot_then_events(served) -> None:
    daemon, server, path = served
    conn = socket.socket(socket.AF_UNIX)
    conn.settimeout(5)
    conn.connect(str(path))
    conn.sendall(b"subscribe\n")
    stream = _lines(conn)
    first = next(stream)
    assert first["event"] == "snapshot" and first["you"]["id"] == "laptop"

    daemon.rules.set_rule("send", "phone", False)
    event = next(stream)
    assert event["event"] == "rules" and event["send_to"] == {"phone": False}
    assert event["changed"] == {"direction": "send", "device_id": "phone", "allowed": False}

    daemon.rules.set_paused(True)
    assert next(stream)["paused"] is True

    daemon.feed.publish({"event": "flow", "v": 1, "dir": "in", "from": "phone", "mime": "text/plain", "bytes": 3, "time": 1})
    assert next(stream)["event"] == "flow"

    # makefile() keeps the descriptor open past close(): hang up for real.
    conn.shutdown(socket.SHUT_RDWR)
    conn.close()
    deadline = time.monotonic() + 5
    while daemon.feed.subscribers and time.monotonic() < deadline:
        time.sleep(0.05)
    assert daemon.feed.subscribers == 0, "the stream ends when the client hangs up"


def test_subscribe_takes_no_arguments_and_is_limited(served) -> None:
    _, _, path = served
    conn = socket.socket(socket.AF_UNIX)
    conn.settimeout(5)
    conn.connect(str(path))
    conn.sendall(b"subscribe now\n")
    assert conn.makefile().readline().startswith("4 ")
    conn.close()

    conns = []
    try:
        for _ in range(16):
            c = socket.socket(socket.AF_UNIX)
            c.settimeout(5)
            c.connect(str(path))
            c.sendall(b"subscribe\n")
            assert json.loads(c.makefile().readline())["event"] == "snapshot"
            conns.append(c)
        extra = socket.socket(socket.AF_UNIX)
        extra.settimeout(5)
        extra.connect(str(path))
        extra.sendall(b"subscribe\n")
        assert extra.makefile().readline().startswith("4 too many")
        extra.close()
    finally:
        for c in conns:
            c.close()


def test_the_socket_is_private_and_a_slow_subscriber_is_told_it_lagged() -> None:
    feed = StatusFeed()
    sub = feed.open(lambda: {"event": "snapshot"})
    for n in range(300):
        feed.publish({"event": "flow", "n": n})
    first = sub.get(0)
    assert first["event"] == "lagged" and first["dropped"] == 300 - 256
    assert sub.get(0)["n"] == 300 - 256
    sub.close()
    assert feed.subscribers == 0


def test_the_cli_prints_the_reply_and_streams_events(served, capsys) -> None:
    daemon, _, path = served
    assert run_cli(["status", "--socket", str(path)]) == 0
    assert json.loads(capsys.readouterr().out)["you"]["id"] == "laptop"
    assert run_cli(["pause", "on", "--socket", str(path)]) == 0
    assert capsys.readouterr().out.strip() == "paused"
    assert run_cli(["rules", "set", "send", "phone", "off", "--socket", str(path)]) == 0
    assert run_cli(["rules", "get", "--socket", str(path)]) == 0
    assert json.loads(capsys.readouterr().out.splitlines()[-1])["send_to"] == {"phone": False}
    assert run_cli(["rules", "set", "send", "phone", "maybe", "--socket", str(path)]) == 4
    assert run_cli(["status", "--socket", str(path) + ".nobody"]) == 2

    env = dict(os.environ, CLIPSYNC_CONTROL_SOCKET=str(path))
    proc = subprocess.Popen(
        [sys.executable, "-m", "clipsync.cli", "subscribe"],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env,
        cwd=Path(__file__).resolve().parents[1],
    )
    try:
        assert json.loads(proc.stdout.readline())["event"] == "snapshot"
        daemon.rules.set_paused(False)
        assert json.loads(proc.stdout.readline())["event"] == "rules"
    finally:
        proc.terminate()
        proc.wait(timeout=10)
