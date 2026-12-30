"""Early signal for a state value that is on its way, version 1.

``docs/design/incoming-status-feed.md`` section 3. A state frame is one WebSocket message, so
a receiver learns of a large value only when the whole frame has reached it. Two moments are
earlier and cheap:

* the author is about to upload: it sends ``state_coming`` with phase ``sending`` just before
  the state frame, on the same connection, and the hub passes it on at once;
* the hub is about to send the frame to a receiver: it sends that receiver ``state_coming``
  with phase ``forwarding`` first (for every forwarded frame, announced or not).

``state_dropped`` tells a receiver that an announced version will not come (``superseded``:
the hub holds a newer value; ``rejected``: the hub refused the frame).

Opt in: a member sends ``coming_sub`` after its hello; the hub answers ``coming_ready`` and
only then sends it the two frames above. A member announces its own sends only after
``coming_ready``. Old hubs and old members see nothing new.

Generic: it speaks of "a value for state key K, version V, N bytes, label M". Nothing here
carries content or a hash of it; every field is already in the frame's clear header.

Pure Python and stdlib only; it never imports clipsync.
"""

from __future__ import annotations

import json
from collections import OrderedDict
from typing import Any, Iterable, Mapping

from meshcore.coordination import StateVersion, is_valid_state_key
from meshcore.messages import (
    COMING_VERSION,
    CONTROL_COMING_READY,
    CONTROL_COMING_SUB,
    CONTROL_STATE_COMING,
    CONTROL_STATE_DROPPED,
    MAX_DEVICE_ID_CHARS,
    MAX_TO_IDS,
    _MIME_RE,
)

__all__ = [
    "DROP_REASONS",
    "MAX_PENDING_PER_AUTHOR",
    "PHASES",
    "PHASE_FORWARDING",
    "PHASE_SENDING",
    "REASON_REJECTED",
    "REASON_SUPERSEDED",
    "Announced",
    "decode_coming",
    "encode_coming_ready",
    "encode_coming_sub",
    "encode_state_coming",
    "encode_state_dropped",
    "parse_version",
    "version_list",
]

PHASE_SENDING = "sending"
PHASE_FORWARDING = "forwarding"
PHASES = (PHASE_SENDING, PHASE_FORWARDING)
REASON_SUPERSEDED = "superseded"
REASON_REJECTED = "rejected"
DROP_REASONS = (REASON_SUPERSEDED, REASON_REJECTED)
# Announced versions the hub remembers per author and key, waiting for their frame.
MAX_PENDING_PER_AUTHOR = 32
_MAX_WIRE_BYTES = 1 << 40


def _dumps(data: Mapping[str, Any]) -> str:
    return json.dumps(data, sort_keys=True, separators=(",", ":"))


def version_list(version: StateVersion) -> list[Any]:
    """The wire form of a version: ``[wall_ms, counter, author]``."""
    return [version.wall_ms, version.counter, version.author]


def parse_version(raw: Any) -> StateVersion | None:
    if not isinstance(raw, list) or len(raw) != 3:
        return None
    wall_ms, counter, author = raw
    if not isinstance(author, str) or not author or len(author) > MAX_DEVICE_ID_CHARS:
        return None
    try:
        return StateVersion(wall_ms=wall_ms, counter=counter, author=author)
    except (TypeError, ValueError):
        return None


def encode_coming_sub(version: int = COMING_VERSION) -> str:
    return _dumps({"type": CONTROL_COMING_SUB, "v": version})


def encode_coming_ready(version: int) -> str:
    return _dumps({"type": CONTROL_COMING_READY, "v": version})


def encode_state_coming(
    key: str,
    version: StateVersion,
    wire_bytes: int,
    *,
    mime: str | None = None,
    to: Iterable[str] | None = None,
    phase: str = PHASE_SENDING,
) -> str:
    data: dict[str, Any] = {
        "type": CONTROL_STATE_COMING,
        "v": COMING_VERSION,
        "key": key,
        "ver": version_list(version),
        "wire_bytes": int(wire_bytes),
        "mime": mime,
        "phase": phase,
    }
    if to is not None:
        data["to"] = list(to)
    return _dumps(data)


def encode_state_dropped(key: str, version: StateVersion, reason: str) -> str:
    return _dumps(
        {
            "type": CONTROL_STATE_DROPPED,
            "v": COMING_VERSION,
            "key": key,
            "ver": version_list(version),
            "reason": reason,
        }
    )


def _version_field(data: Mapping[str, Any]) -> int | None:
    v = data.get("v")
    return v if type(v) is int and v >= 1 else None


def decode_coming(msg_type: str, data: Mapping[str, Any]) -> dict[str, Any] | None:
    """A checked event for one of the four frames, or ``None`` if it is malformed.

    ``{"event": "ready", "v": N}``,
    ``{"event": "coming", "key", "version", "wire_bytes", "mime", "to", "phase"}``,
    ``{"event": "dropped", "key", "version", "reason"}``,
    ``{"event": "sub", "v": N}``.
    A frame of a higher version than this one speaks is dropped (``None``).
    """
    v = _version_field(data)
    if v is None:
        return None
    if msg_type == CONTROL_COMING_SUB:
        return {"event": "sub", "v": v}
    if msg_type == CONTROL_COMING_READY:
        return {"event": "ready", "v": v}
    if v > COMING_VERSION:
        return None
    key = data.get("key")
    if not isinstance(key, str) or not is_valid_state_key(key):
        return None
    version = parse_version(data.get("ver"))
    if version is None:
        return None
    if msg_type == CONTROL_STATE_DROPPED:
        reason = data.get("reason")
        if not isinstance(reason, str) or not reason or len(reason) > 32:
            return None
        return {"event": "dropped", "key": key, "version": version, "reason": reason}
    if msg_type != CONTROL_STATE_COMING:
        return None
    wire_bytes = data.get("wire_bytes")
    if type(wire_bytes) is not int or not (0 <= wire_bytes <= _MAX_WIRE_BYTES):
        return None
    mime = data.get("mime")
    if mime is not None and (not isinstance(mime, str) or not _MIME_RE.match(mime)):
        return None
    phase = data.get("phase")
    if phase not in PHASES:
        return None
    to_raw = data.get("to")
    to: tuple[str, ...] | None = None
    if to_raw is not None:
        if (
            not isinstance(to_raw, list)
            or len(to_raw) > MAX_TO_IDS
            or not all(isinstance(i, str) and 1 <= len(i) <= MAX_DEVICE_ID_CHARS for i in to_raw)
        ):
            return None
        to = tuple(to_raw)
    return {
        "event": "coming",
        "key": key,
        "version": version,
        "wire_bytes": wire_bytes,
        "mime": mime,
        "to": to,
        "phase": phase,
    }


class Announced:
    """The hub's memory of announced versions whose frame has not come yet.

    For each ``(key, version)`` the device ids that were told (``state_coming``), so that a
    ``state_dropped`` reaches exactly them. Bounded: at most
    :data:`MAX_PENDING_PER_AUTHOR` per author and key; past that the oldest is forgotten
    silently. Not thread safe: the hub uses it on its event loop only.
    """

    def __init__(self, limit: int = MAX_PENDING_PER_AUTHOR) -> None:
        self._limit = limit
        self._by_slot: dict[tuple[str, str], OrderedDict[StateVersion, set[str]]] = {}

    def add(self, key: str, version: StateVersion, told: Iterable[str]) -> None:
        slot = self._by_slot.setdefault((version.author, key), OrderedDict())
        slot.setdefault(version, set()).update(told)
        slot.move_to_end(version)
        while len(slot) > self._limit:
            slot.popitem(last=False)

    def pop(self, key: str, version: StateVersion) -> set[str] | None:
        """The devices told of this version (and forget it), or ``None`` if never announced."""
        slot = self._by_slot.get((version.author, key))
        if slot is None:
            return None
        told = slot.pop(version, None)
        if not slot:
            self._by_slot.pop((version.author, key), None)
        return told

    def count(self, author: str | None = None) -> int:
        return sum(
            len(slot)
            for (who, _key), slot in self._by_slot.items()
            if author is None or who == author
        )
