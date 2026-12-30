#!/usr/bin/env python3
"""A fake clipsync control socket that replays scripted ``incoming`` scenarios.

For readers of the incoming feed (Win11Clip) to test their placeholders with no network, no
second device and no real clipsync (docs/design/incoming-status-feed.md section 12.3):

    python3 scripts/fake_incoming_feed.py --socket /tmp/x/control.sock --scenario three

Each ``subscribe`` connection gets a snapshot, then the scenario's events with their delays.
``status`` gets the snapshot. Anything else is answered ``0 ok`` (``ignore-next``, ``send``).

Scenarios (the design's F cases):

* ``one`` (F1): one image, sending to arrived in about 2 s;
* ``three`` (F2): three images at once, arriving 2, 1, 3;
* ``big`` (F3): a 10.5 MB frame, slow but steady (about 8 s);
* ``failed`` (F4): one image per failure reason;
* ``timeout`` (F5): announced, never comes (short deadline), then arrives late;
* ``two`` (F6): two senders at once, the older one superseded;
* ``restart`` (F7): EOF mid-transfer, then a new session whose replay arrives;
* ``old`` (F14): an old daemon: no ``features``, no ``incoming``.

This script never touches a clipboard. It only serves the socket path it is given (0600).
Stdlib only.
"""

from __future__ import annotations

import argparse
import json
import os
import socket
import sys
import threading
import time
from pathlib import Path

DEVICES = [
    {"id": "tablet-1", "name": "Tablet", "kind": "tablet", "color": 2, "online": True,
     "last_seen": 0, "self": False, "send": True, "receive": True},
    {"id": "phone-1", "name": "Pixel", "kind": "phone", "color": 3, "online": True,
     "last_seen": 0, "self": False, "send": True, "receive": True},
    {"id": "laptop-1", "name": "Laptop", "kind": "laptop", "color": 0, "online": True,
     "last_seen": 0, "self": True},
]
SENDERS = {d["id"]: d for d in DEVICES}
REASONS = ["superseded", "rejected", "too_large", "undecryptable", "invalid", "write_failed"]


def _now_ms() -> int:
    return int(time.time() * 1000)


class Scenario:
    """Events with the pause before each; ``eof`` ends the stream there."""

    def __init__(self, session: str, base: int) -> None:
        self.session = session
        self.steps: list[tuple[float, dict | str]] = []
        self.base = base  # the clips' versions: the same clip keeps its id across streams

    def entry(self, n: int, sender: str, state: str, *, wire: int = 3_000_000, kind: str = "image",
              reason: str | None = None, late: bool = False, size: int | None = None,
              deadline_s: float | None = 30.0, written: bool = True) -> dict:
        info = SENDERS[sender]
        wall = self.base + 100 * n
        now = _now_ms()
        event = {
            "event": "incoming", "v": 1, "session": self.session,
            "id": f"{wall}.0.{sender}",
            "from": {"id": sender, "name": info["name"], "kind": info["kind"], "color": info["color"]},
            "order": [wall, 0], "kind": kind, "mime": "image/png" if kind == "image" else "text/plain",
            "wire_bytes": wire, "size": size, "state": state, "progress": None,
            "started": now, "updated": now,
            "deadline": None if state in ("arrived", "failed", "timed_out") or deadline_s is None
            else now + int(deadline_s * 1000),
            "reason": reason, "late": late,
        }
        if state == "arrived":
            event["on_clipboard"] = True
            event["written"] = written
        return event

    def add(self, delay: float, event: dict | str) -> None:
        self.steps.append((delay, event))


def build(name: str, session: str, second: bool = False, base: int | None = None) -> Scenario:
    s = Scenario(session, _now_ms() if base is None else base)
    if name == "one":
        for delay, state in ((0.2, "sending"), (1.0, "forwarding"), (0.6, "writing"), (0.2, "arrived")):
            s.add(delay, s.entry(1, "tablet-1", state, size=2_000_000 if state in ("writing", "arrived") else None))
    elif name == "three":
        for n in (1, 2, 3):
            s.add(0.1, s.entry(n, "tablet-1", "sending"))
        for n in (2, 1, 3):
            for state in ("forwarding", "writing", "arrived"):
                s.add(0.4, s.entry(n, "tablet-1", state))
    elif name == "big":
        s.add(0.2, s.entry(1, "phone-1", "sending", wire=10_500_000, deadline_s=114))
        s.add(5.0, s.entry(1, "phone-1", "forwarding", wire=10_500_000, deadline_s=57))
        s.add(2.5, s.entry(1, "phone-1", "writing", wire=10_500_000, size=5_900_000))
        s.add(0.4, s.entry(1, "phone-1", "arrived", wire=10_500_000, size=5_900_000))
    elif name == "failed":
        for n, reason in enumerate(REASONS, start=1):
            s.add(0.2, s.entry(n, "tablet-1", "forwarding"))
            s.add(0.5, s.entry(n, "tablet-1", "failed", reason=reason))
    elif name == "timeout":
        s.add(0.2, s.entry(1, "tablet-1", "sending", deadline_s=3))
        s.add(3.0, s.entry(1, "tablet-1", "timed_out", reason="no_frame"))
        s.add(4.0, s.entry(1, "tablet-1", "forwarding"))
        s.add(0.5, s.entry(1, "tablet-1", "arrived", late=True))
    elif name == "two":
        s.add(0.2, s.entry(1, "tablet-1", "sending"))
        s.add(0.1, s.entry(2, "phone-1", "sending", kind="text", wire=300))
        s.add(0.3, s.entry(2, "phone-1", "arrived", kind="text", wire=300))
        s.add(1.5, s.entry(1, "tablet-1", "failed", reason="superseded"))
    elif name == "restart":
        if not second:
            s.add(0.2, s.entry(1, "tablet-1", "sending"))
            s.add(0.5, s.entry(1, "tablet-1", "forwarding"))
            s.add(1.0, "eof")
        else:
            s.add(0.5, s.entry(1, "tablet-1", "forwarding"))
            s.add(0.8, s.entry(1, "tablet-1", "writing"))
            s.add(0.2, s.entry(1, "tablet-1", "arrived"))
    elif name != "old":
        raise SystemExit(f"unknown scenario {name!r}")
    return s


def snapshot(session: str, old: bool) -> dict:
    snap = {
        "event": "snapshot", "v": 1, "time": _now_ms(),
        "you": {"id": "laptop-1", "name": "Laptop", "kind": "laptop"},
        "connected": True, "paused": False,
        "hub": {"id": "relay", "name": "TV box", "role": "relay", "self": False},
        "devices": DEVICES,
        "rules": {"paused": False, "send_to": {}, "receive_from": {}},
    }
    if not old:
        snap.update({"features": {"incoming": 1}, "session": session, "incoming": []})
    return snap


class Server:
    def __init__(self, path: Path, scenario: str, loop: bool) -> None:
        self.path = path
        self.scenario = scenario
        self.loop = loop
        self.connections = 0
        self.lock = threading.Lock()
        self.base = _now_ms()

    def serve(self) -> None:
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self.path.exists():
            self.path.unlink()
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.bind(str(self.path))
        os.chmod(self.path, 0o600)
        sock.listen(8)
        print(f"fake incoming feed on {self.path}, scenario {self.scenario}", flush=True)
        try:
            while True:
                conn, _ = sock.accept()
                threading.Thread(target=self.handle, args=(conn,), daemon=True).start()
        finally:
            sock.close()
            self.path.unlink(missing_ok=True)

    def handle(self, conn: socket.socket) -> None:
        with conn:
            line = b""
            while not line.endswith(b"\n") and len(line) < 512:
                chunk = conn.recv(512)
                if not chunk:
                    return
                line += chunk
            command = line.decode("utf-8", "replace").strip()
            old = self.scenario == "old"
            with self.lock:
                self.connections += 1 if command == "subscribe" else 0
                second = self.connections > 1
            session = "fakeses2" if (second and self.scenario == "restart") else "fakeses1"
            if command == "status":
                conn.sendall(b"0 " + json.dumps(snapshot(session, old)).encode() + b"\n")
                return
            if command != "subscribe":
                conn.sendall(b"0 ok\n")
                return
            try:
                conn.sendall(json.dumps(snapshot(session, old)).encode() + b"\n")
                while True:
                    for delay, event in build(self.scenario, session, second, self.base).steps:
                        time.sleep(delay)
                        if event == "eof":
                            return
                        conn.sendall(json.dumps(event, separators=(",", ":")).encode() + b"\n")
                    if not self.loop:
                        break
                    time.sleep(3)
                while conn.recv(1):  # keep the stream open until the reader leaves
                    pass
            except OSError:
                return


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--socket", required=True, help="where to serve (a path you own)")
    parser.add_argument("--scenario", default="one",
                        choices=["one", "three", "big", "failed", "timeout", "two", "restart", "old"])
    parser.add_argument("--loop", action="store_true", help="repeat the scenario on each stream")
    args = parser.parse_args(argv)
    try:
        Server(Path(args.socket), args.scenario, args.loop).serve()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
