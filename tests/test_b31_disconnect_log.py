"""B31: "Transport disconnected after poll" is logged once, then at most every 30 s.

A member without a hub polls about five times a second; one line per pass flooded the
journal. The first line still appears at once, a repeat carries a count, and coming back
is logged once.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import threading
import time

from clipsync.clipboard import FakeClipboard
from clipsync.config import DaemonConfig
from clipsync.daemon import ClipboardDaemon
from clipsync.state_transport import MeshStateTransport
from meshcore.config import GroupConfig, MeshConfig, RelayConfig
from meshcore.hub import HubServer
from meshcore.node import Node

LOGGER = "clipsync.daemon"


class _Hubless:
    """A transport whose connect() works but which never gets a hub (the mesh case)."""

    def __init__(self) -> None:
        self.connected = False

    def connect(self) -> None:
        pass

    def close(self) -> None:
        self.connected = False

    def send(self, frame: bytes) -> None:
        pass

    def recv(self) -> list[bytes]:
        return []


class _Time:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


def _daemon(transport: _Hubless, time_: _Time) -> ClipboardDaemon:
    cfg = DaemonConfig(
        device_id="lap", relay_url="ws://127.0.0.1:8765/", token="tok", poll_interval=0.2
    )
    return ClipboardDaemon(cfg, clipboard=FakeClipboard(), transport=transport, clock=time_)


class _Collect(logging.Handler):
    """Attached to the logger itself: ROS pytest plugins can make loggers non-propagating,
    and with propagation a second handler on the root would see every record twice."""

    def __init__(self) -> None:
        super().__init__(logging.INFO)
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)


@contextlib.contextmanager
def _capture():
    logger = logging.getLogger(LOGGER)
    handler = _Collect()
    old_level = logger.level
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    try:
        yield handler.records
    finally:
        logger.removeHandler(handler)
        logger.setLevel(old_level)


def test_warns_once_then_at_most_every_30_seconds_with_a_count() -> None:
    with _capture() as records:
        time_ = _Time()
        daemon = _daemon(_Hubless(), time_)
        # 0.2 s per pass, 100 s of no hub: 500 passes.
        daemon.run(max_iterations=500, sleep=time_.sleep)

    warnings = [r for r in records if r.levelno == logging.WARNING]
    assert warnings[0].getMessage() == "Transport disconnected after poll"
    # First at t=0, then about every 30 s: at 30, 60, 90 s. Never one per pass.
    assert 3 <= len(warnings) <= 5, [w.getMessage() for w in warnings]
    for repeat in warnings[1:]:
        text = repeat.getMessage()
        assert text.startswith("Transport still disconnected")
        count = int(text.split("(")[1].split()[0])
        assert count > 50  # many passes were folded into the one line


class _Flapping(_Hubless):
    """A link that is up at one look and gone at the next (a hub that hangs up after the hello)."""

    def __init__(self) -> None:
        super().__init__()
        self.looks = 0

    @property
    def connected(self) -> bool:
        self.looks += 1
        return (self.looks // 2) % 2 == 1

    @connected.setter
    def connected(self, value: bool) -> None:
        pass


def test_a_flapping_link_does_not_flood_the_log() -> None:
    """100 s of up, down, up, down: the 30 s limit must hold across the reconnects too."""
    with _capture() as records:
        time_ = _Time()
        daemon = _daemon(_Flapping(), time_)
        daemon.run(max_iterations=500, sleep=time_.sleep)
        elapsed = time_.now - 1000.0

    lines = [r.getMessage() for r in records]
    # At most 3 outages are named in any 30 s, each with its "connected again".
    assert len(lines) <= 6 * (int(elapsed // 30) + 1), f"{len(lines)} lines in {elapsed:.0f} s"
    assert any("not logged" in line for line in lines), lines[:12]


class _FarRefusingHub(HubServer):
    """Hangs up after the hello, one round trip (100 ms) late, as a hub across a tailnet does."""

    async def _handler(self, ws, *args) -> None:
        async for _hello in ws:
            await asyncio.sleep(0.1)
            await ws.close(1008, "Group mismatch")
            return


def test_a_member_refused_by_the_hub_does_not_flood_the_log(tmp_path) -> None:
    """Real nodes: the hub takes the token, then hangs up on every connection."""
    token = "b31-flap-token"
    hub = _FarRefusingHub(groups=(GroupConfig(id="g", token=token),), port=0)
    hub.start()
    node = Node(
        MeshConfig(
            device_id="lap",
            name="lap",
            group_id="g",
            token=token,
            bind="127.0.0.1",
            port=0,
            relay=RelayConfig(f"127.0.0.1:{hub.port}"),
            state_dir=str(tmp_path),
        )
    )
    cfg = DaemonConfig(
        device_id="lap", relay_url="ws://127.0.0.1:8765/", token=token, poll_interval=0.05
    )
    daemon = ClipboardDaemon(cfg, clipboard=FakeClipboard(), transport=MeshStateTransport(node))
    stop = threading.Event()
    thread = threading.Thread(target=daemon.run, kwargs={"stop_event": stop}, daemon=True)
    try:
        with _capture() as records:
            thread.start()
            time.sleep(4.0)
            stop.set()
            thread.join(timeout=10.0)
    finally:
        stop.set()
        daemon.close()
        hub.stop()

    lines = [r.getMessage() for r in records]
    assert len(lines) <= 6, f"{len(lines)} lines in 4 s: {lines[:8]}"


def test_a_new_outage_warns_again_at_once() -> None:
    with _capture() as records:
        time_ = _Time()
        transport = _Hubless()
        daemon = _daemon(transport, time_)
        daemon.run(max_iterations=10, sleep=time_.sleep)
        transport.connected = True
        daemon.run(max_iterations=3, sleep=time_.sleep)
        transport.connected = False
        daemon.run(max_iterations=10, sleep=time_.sleep)

    messages = [(r.levelno, r.getMessage()) for r in records]
    assert messages == [
        (logging.WARNING, "Transport disconnected after poll"),
        (logging.INFO, "Transport connected again"),
        (logging.WARNING, "Transport disconnected after poll"),
    ]
