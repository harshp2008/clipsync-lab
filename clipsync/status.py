"""Status feed of the daemon: snapshots and an event stream for the UIs.

Builds the JSON the ``status`` command prints and the events ``subscribe`` streams
(docs/design/status-protocol.md). It carries who is online, who the hub is, the routing
rules and which of this device's clips went where, never content and never a hash.

Stdlib only.
"""

from __future__ import annotations

import collections
import threading
import time
from typing import Any, Callable, Mapping

from .control import Subscription
from .rules import Rules

__all__ = ["STATUS_VERSION", "StatusFeed", "decorate_devices", "now_ms"]

STATUS_VERSION = 1
_QUEUE_LIMIT = 256


def now_ms() -> int:
    """Wall-clock time in milliseconds."""
    return int(time.time() * 1000)


def decorate_devices(
    devices: list[dict[str, Any]], rules: Rules | None, self_id: str
) -> list[dict[str, Any]]:
    """Add ``self`` and the effective ``send`` / ``receive`` switches to each device."""
    out = []
    for device in devices:
        item = dict(device)
        item["self"] = item["id"] == self_id
        item["send"] = rules.send_allowed(item["id"]) if rules is not None else True
        item["receive"] = rules.receive_allowed(item["id"]) if rules is not None else True
        out.append(item)
    return out


class _Subscription(Subscription):
    def __init__(self, feed: "StatusFeed", initial: dict[str, Any]) -> None:
        self.initial = initial
        self._feed = feed
        self._events: collections.deque[dict[str, Any]] = collections.deque()
        self._wake = threading.Condition()
        self._lost = 0
        self._closed = False

    def push(self, event: dict[str, Any]) -> None:
        with self._wake:
            if len(self._events) >= _QUEUE_LIMIT:
                # A slow reader loses the oldest events and is told so.
                self._events.popleft()
                self._lost += 1
            self._events.append(event)
            self._wake.notify()

    def get(self, timeout: float) -> dict[str, Any] | None:
        with self._wake:
            if not self._events and not self._closed:
                self._wake.wait(timeout)
            if self._lost:
                lost, self._lost = self._lost, 0
                return {"event": "lagged", "v": STATUS_VERSION, "dropped": lost}
            return self._events.popleft() if self._events else None

    def close(self) -> None:
        self._closed = True
        self._feed._remove(self)  # noqa: SLF001
        with self._wake:
            self._wake.notify_all()


class StatusFeed:
    """Fan events out to every ``subscribe`` stream. Thread safe; never blocks a publisher."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._subscriptions: list[_Subscription] = []

    def publish(self, event: Mapping[str, Any]) -> None:
        """Send an event to every subscriber."""
        with self._lock:
            targets = list(self._subscriptions)
        for subscription in targets:
            subscription.push(dict(event))

    def open(self, snapshot: Callable[[], dict[str, Any]]) -> Subscription:
        """Start a stream whose first event is ``snapshot()``.

        The stream is registered before the snapshot is taken: an event that lands in
        between is then delivered twice at worst, never lost.
        """
        subscription = _Subscription(self, {})
        with self._lock:
            self._subscriptions.append(subscription)
        subscription.initial = snapshot()
        return subscription

    def _remove(self, subscription: _Subscription) -> None:
        with self._lock:
            if subscription in self._subscriptions:
                self._subscriptions.remove(subscription)

    @property
    def subscribers(self) -> int:
        """Number of live subscriptions."""
        with self._lock:
            return len(self._subscriptions)
