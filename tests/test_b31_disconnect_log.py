"""B31: "Transport disconnected after poll" is logged once, then at most every 30 s.

A member without a hub polls about five times a second; one line per pass flooded the
journal. The first line still appears at once, a repeat carries a count, and coming back
is logged once.
"""

from __future__ import annotations

import contextlib
import logging

from clipsync.clipboard import FakeClipboard
from clipsync.config import DaemonConfig
from clipsync.daemon import ClipboardDaemon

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
