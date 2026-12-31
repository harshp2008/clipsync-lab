"""Delivery acknowledgements, versions 1 and 2 (docs/design/delivery-acks.md).

Opt-in control messages and the retry state of a member's latest own clip. A clip's ID is
its state version, which already travels in the clear frame header; no message here ever
carries content or a hash of it.

Pure Python and stdlib only; it never imports clipsync.
"""

from __future__ import annotations

import json
import threading
import time
from typing import Any, Callable, Iterable, Mapping

from meshcore.coordination import StateVersion
from meshcore.messages import (
    ACK_VERSION,
    CONTROL_ACK_READY,
    CONTROL_ACK_SUB,
    ACK_TYPES,
    CONTROL_CLIP_ACK,
    CONTROL_CLIP_HELD,
    CONTROL_ITEM_ACK,
    CONTROL_ITEM_HELD,
    HELD_TYPES,
    MAX_DEVICE_ID_CHARS,
)

__all__ = [
    "DeliveryTracker",
    "RECONNECT",
    "RETRANSMIT",
    "RETRY_AFTER_S",
    "TTL_S",
    "clip_id",
    "decode_ack",
    "encode_ack_ready",
    "encode_ack_sub",
    "encode_clip_ack",
    "encode_clip_held",
    "encode_item_ack",
    "encode_item_held",
    "item_id",
    "parse_clip_id",
    "parse_item_id",
]

RETRY_AFTER_S = 2.0
TTL_S = 600.0
# Extra wait per byte of frame, so a large image is not sent again while still uploading.
SLOW_BYTES_PER_S = 1_000_000
# Once the hub says it holds the clip, the resend waits for the receivers to download it too:
# a resend makes the hub forward the whole frame again to everyone still waiting, so a resend
# while they are mid-download doubles their traffic (2026-12-18: an 8 MB image to two phones
# was resent after 17 s and took 34 to 36 s instead of about 17 s). Phones on the built-in
# Tailscale download at about 1 MB/s shared; this allows a quarter of that.
HELD_BYTES_PER_S = 250_000
# How often a clip that is still uploading is looked at again.
UPLOAD_POLL_S = 1.0

RETRANSMIT = "retransmit"
RECONNECT = "reconnect"


def item_id(version: StateVersion) -> list[Any]:
    """The wire form of an item's ID: ``[wall_ms, counter, author]``."""
    return [version.wall_ms, version.counter, version.author]


def parse_item_id(raw: Any) -> StateVersion | None:
    if not isinstance(raw, list) or len(raw) != 3:
        return None
    wall_ms, counter, author = raw
    if not isinstance(author, str) or len(author) > MAX_DEVICE_ID_CHARS:
        return None
    try:
        return StateVersion(wall_ms=wall_ms, counter=counter, author=author)
    except ValueError:
        return None


# Version 1 names, kept for callers from before the library cut (plan Part 1a).
clip_id = item_id
parse_clip_id = parse_item_id


def _dumps(data: Mapping[str, Any]) -> str:
    return json.dumps(data, sort_keys=True, separators=(",", ":"))


def _check_version(v: int) -> int:
    if isinstance(v, bool) or not isinstance(v, int) or not (1 <= v <= ACK_VERSION):
        raise ValueError(f"ack version must be 1 to {ACK_VERSION}, got {v!r}")
    return v


def encode_ack_sub(v: int = ACK_VERSION) -> str:
    """The member's opt-in, naming the highest ack version it speaks."""
    return _dumps({"type": CONTROL_ACK_SUB, "v": _check_version(v)})


def encode_ack_ready(version: int) -> str:
    return _dumps({"type": CONTROL_ACK_READY, "v": version})


def encode_item_held(version: StateVersion, waiting: Iterable[str], v: int = ACK_VERSION) -> str:
    """The hub holds the item; ``waiting`` have not confirmed it. ``v`` is the version the
    author's link agreed (``ack_ready``): version 1 uses the old name ``clip_held``."""
    name = CONTROL_ITEM_HELD if _check_version(v) >= 2 else CONTROL_CLIP_HELD
    return _dumps({"type": name, "v": v, "id": item_id(version), "waiting": sorted(waiting)})


def encode_item_ack(version: StateVersion, sender: str | None = None, v: int = ACK_VERSION) -> str:
    """``sender`` is added by the hub: which device confirmed. Version 1 is ``clip_ack``."""
    name = CONTROL_ITEM_ACK if _check_version(v) >= 2 else CONTROL_CLIP_ACK
    data: dict[str, Any] = {"type": name, "v": v, "id": item_id(version)}
    if sender is not None:
        data["from"] = sender
    return _dumps(data)


def encode_clip_held(version: StateVersion, waiting: Iterable[str]) -> str:
    """Version 1 form (``clip_held``), for a link that agreed version 1."""
    return encode_item_held(version, waiting, v=1)


def encode_clip_ack(version: StateVersion, sender: str | None = None) -> str:
    """Version 1 form (``clip_ack``), for a link that agreed version 1."""
    return encode_item_ack(version, sender, v=1)


def decode_ack(msg_type: str, data: Mapping[str, Any]) -> dict[str, Any] | None:
    """A message from the hub as an event, or ``None`` to ignore it. Both names of each
    message are accepted at any version this side speaks."""
    number = data.get("v")
    if isinstance(number, bool) or not isinstance(number, int) or not (1 <= number <= ACK_VERSION):
        return None
    if msg_type == CONTROL_ACK_READY:
        return {"event": "ready", "v": number}
    version = parse_item_id(data.get("id"))
    if version is None:
        return None
    if msg_type in HELD_TYPES:
        waiting = data.get("waiting")
        if not isinstance(waiting, list) or not all(isinstance(x, str) for x in waiting):
            return None
        return {"event": "held", "id": version, "waiting": list(waiting)}
    if msg_type in ACK_TYPES:
        sender = data.get("from")
        if not isinstance(sender, str) or not sender:
            return None
        return {"event": "ack", "id": version, "from": sender}
    return None


class DeliveryTracker:
    """When to send the latest own clip again, and when to give the link up.

    One clip at a time: publishing another forgets the one before. :meth:`sent` arms the
    timer and :meth:`tick` answers, at most once each per clip, ``RETRANSMIT`` and then,
    if the hub has said nothing since that resend, ``RECONNECT``.
    """

    def __init__(
        self,
        clock: Callable[[], float] = time.monotonic,
        retry_after: float = RETRY_AFTER_S,
        ttl: float = TTL_S,
    ) -> None:
        self._clock = clock
        self._retry_after = retry_after
        self._ttl = ttl
        self._lock = threading.Lock()
        self._clear()

    def _clear(self) -> None:
        self._version: StateVersion | None = None
        self._item: Any = None
        self._created = 0.0
        self._wait = self._retry_after
        self._held_wait = self._retry_after
        self._deadline: float | None = None
        self._retried = False
        self._reconnected = False
        self._heard = False
        self._uploading = False
        self._acked: set[str] = set()
        self._waiting: set[str] | None = None

    @property
    def pending(self) -> StateVersion | None:
        """The clip not yet confirmed by everybody who should, or ``None``."""
        with self._lock:
            return self._version

    def published(self, version: StateVersion, nbytes: int, item: Any = None) -> None:
        with self._lock:
            self._clear()
            self._version = version
            self._item = item
            self._created = self._clock()
            self._wait = self._retry_after + nbytes / SLOW_BYTES_PER_S
            self._held_wait = self._retry_after + nbytes / HELD_BYTES_PER_S

    def replace_item(self, version: StateVersion, item: Any) -> None:
        """A newer form of the same clip to resend (its hub copy changed, plan Part 1b-d)."""
        with self._lock:
            if version == self._version:
                self._item = item

    def sent(self, version: StateVersion) -> None:
        """The clip is being put on a live connection (call before sending: replies are quick)."""
        with self._lock:
            if version == self._version:
                self._deadline = self._clock() + self._wait
                self._heard = False

    def connected(self) -> None:
        """A new connection: nothing runs until the clip is sent on it."""
        with self._lock:
            self._deadline = None
            self._heard = False
            self._uploading = False

    def held(self, version: StateVersion, waiting: Iterable[str]) -> None:
        with self._lock:
            if version != self._version:
                return
            self._heard = True
            self._waiting = set(waiting) - self._acked
            if not self._waiting:
                self._clear()
            elif self._deadline is not None:
                # The hub has it: give the receivers time to download before a resend.
                self._deadline = max(self._deadline, self._clock() + self._held_wait)

    def acked(self, version: StateVersion, device_id: str) -> None:
        with self._lock:
            if version != self._version:
                return
            self._heard = True
            self._acked.add(device_id)
            if self._waiting is not None:
                self._waiting.discard(device_id)
                if not self._waiting:
                    self._clear()

    def superseded(self, version: StateVersion) -> None:
        """A newer clip from somewhere else is the group's value now."""
        with self._lock:
            if self._version is not None and version > self._version:
                self._clear()

    def cancel(self) -> None:
        with self._lock:
            self._clear()

    def tick(self, uploading: bool = False) -> tuple[str, StateVersion, Any] | None:
        """``(action, version, item)`` when something is due now.

        ``uploading``: what was sent is still leaving this device, and moving. The hub cannot
        have answered yet, so nothing is due; the wait starts again once it has left (B65).
        """
        with self._lock:
            if self._version is None:
                return None
            now = self._clock()
            if now - self._created >= self._ttl:
                self._clear()
                return None
            if self._deadline is None or now < self._deadline:
                return None
            if uploading:
                self._uploading = True
                self._deadline = now + UPLOAD_POLL_S
                return None
            if self._uploading:
                self._uploading = False
                self._deadline = now + self._retry_after
                return None
            self._deadline = None
            if not self._retried:
                self._retried = True
                return (RETRANSMIT, self._version, self._item)
            if not self._heard and not self._reconnected:
                self._reconnected = True
                return (RECONNECT, self._version, self._item)
            return None
