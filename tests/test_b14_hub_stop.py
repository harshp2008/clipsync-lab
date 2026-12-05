"""B14: a stopping hub must not take reconnects, so ``stop()`` returns promptly.

Before the fix, on websockets 10.4 a member that reconnected while the hub was
closing its clients got a fresh connection on the still-open listening socket,
and ``stop()`` then sat out its whole 5 s join.
"""

from __future__ import annotations

import asyncio
import threading
import time

from meshcore.hub import HubServer
from meshcore.link import ws_connect

TOKEN = "b14-test-token"
# Comfortably below the 5 s join timeout the bug used to hit, and well above
# a normal stop (tens of milliseconds) even on a loaded machine.
STOP_BUDGET_S = 2.0


class _EagerReconnector:
    """A client that reconnects the moment its connection drops, like a member."""

    def __init__(self, port: int) -> None:
        self.url = f"ws://127.0.0.1:{port}/"
        self.connected_at: list[float] = []
        self.first_connect = threading.Event()
        self._done = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._done.set()
        self._thread.join(timeout=10)
        assert not self._thread.is_alive()

    def _run(self) -> None:
        asyncio.run(self._loop())

    async def _loop(self) -> None:
        while not self._done.is_set():
            try:
                ws = await asyncio.wait_for(ws_connect(self.url, TOKEN, open_timeout=1), 2)
            except Exception:
                await asyncio.sleep(0.005)
                continue
            self.connected_at.append(time.monotonic())
            self.first_connect.set()
            try:
                while not self._done.is_set():
                    try:
                        await asyncio.wait_for(ws.recv(), 0.05)
                    except asyncio.TimeoutError:
                        continue
            except Exception:
                pass  # closed by the hub: reconnect at once
            finally:
                try:
                    await asyncio.wait_for(ws.close(), 1)
                except Exception:
                    pass


def _stop_with_reconnecting_member() -> tuple[float, float, _EagerReconnector]:
    hub = HubServer(token=TOKEN, port=0)
    hub.start()
    member = _EagerReconnector(hub.port)
    member.start()
    try:
        assert member.first_connect.wait(5), "member never connected"
        started = time.monotonic()
        hub.stop()
        finished = time.monotonic()
    finally:
        member.stop()
        hub.stop()
    return started, finished, member


def test_stop_returns_promptly_while_a_member_reconnects():
    started, finished, _member = _stop_with_reconnecting_member()
    assert finished - started < STOP_BUDGET_S, f"stop() took {finished - started:.2f} s"


def test_no_connection_is_accepted_after_stop_returns():
    _started, finished, member = _stop_with_reconnecting_member()
    late = [t for t in member.connected_at if t > finished]
    assert late == []


def test_stop_is_repeatable_on_the_same_port():
    hub = HubServer(token=TOKEN, port=0)
    hub.start()
    port = hub.port
    member = _EagerReconnector(port)
    member.start()
    try:
        assert member.first_connect.wait(5)
        for _ in range(3):
            started = time.monotonic()
            hub.stop()
            assert time.monotonic() - started < STOP_BUDGET_S
            hub = HubServer(token=TOKEN, port=port)
            hub.start()
            # The member finds the new hub on the same port.
            count = len(member.connected_at)
            deadline = time.monotonic() + 5
            while len(member.connected_at) == count and time.monotonic() < deadline:
                time.sleep(0.01)
            assert len(member.connected_at) > count
    finally:
        member.stop()
        hub.stop()
