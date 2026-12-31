"""The ``incoming`` feed: clips on their way to this device, for placeholders (Win11Clip).

``docs/design/incoming-status-feed.md`` section 4. One entry per clip, keyed by the clip's
version (``"<wall_ms>.<counter>.<author>"``), moving through

    sending -> forwarding -> writing -> arrived        (final)
                                     -> failed         (final, with a reason)
                                     -> timed_out      (comes back to life if the clip shows up)

Each change is one ``incoming`` event on the control socket's ``subscribe`` stream, and the
snapshot lists the entries still in progress plus those that ended in the last 60 s.

The early states come from meshcore's early signal (``Node.on_state_coming`` /
``on_state_dropped``), the later ones from the sync engine as it writes the clipboard. Nothing
here carries clip content or a hash of it, and event lines are never logged.

Stdlib only. Thread safe: the link thread, the hub's loop and the poll loop all report here.
"""

from __future__ import annotations

import secrets
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any, Callable

from meshcore.coordination import StateVersion

__all__ = [
    "ENDED_KEEP_S",
    "FEED_VERSION",
    "MAX_LISTED",
    "IncomingFeed",
    "entry_id",
    "kind_of",
]

FEED_VERSION = 1

SENDING = "sending"
FORWARDING = "forwarding"
WRITING = "writing"
ARRIVED = "arrived"
FAILED = "failed"
TIMED_OUT = "timed_out"
_RANK = {SENDING: 0, FORWARDING: 1, WRITING: 2}
_FINAL = (ARRIVED, FAILED)

# Timers (design section 5). Starting values from the design; the record of the build run
# says what was measured.
SENDING_BASE_S = 30.0
SENDING_PER_MB_S = 8.0
FORWARDING_BASE_S = 15.0
FORWARDING_PER_MB_S = 4.0
MAX_TOTAL_S = 600.0  # the delivery-ack limit
# Ended entries stay in the snapshot this long, at most MAX_LISTED entries in all.
ENDED_KEEP_S = 60.0
MAX_LISTED = 64
# Hard cap on what is remembered at all (in progress included): the oldest go first.
_MAX_ENTRIES = 256


def entry_id(version: StateVersion) -> str:
    """The stable id of a clip: the same clip always gets the same one."""
    return f"{version.wall_ms}.{version.counter}.{version.author}"


def kind_of(mime: str | None) -> str:
    if not mime:
        return "unknown"
    if mime.startswith("image/"):
        return "image"
    if mime.startswith("text/"):
        return "text"
    return "unknown"


@dataclass
class _Entry:
    version: StateVersion
    sender: dict[str, Any]
    kind: str
    mime: str | None
    wire_bytes: int | None
    state: str
    started_ms: int
    updated_ms: int
    started_mono: float
    deadline_mono: float | None = None
    reason: str | None = None
    late: bool = False
    written: bool | None = None
    size: int | None = None
    ended_mono: float | None = None
    extra: dict[str, Any] = field(default_factory=dict)


class IncomingFeed:
    """The entries and the events. ``publish(event)`` gets every event (a dict)."""

    def __init__(
        self,
        publish: Callable[[dict[str, Any]], None],
        *,
        sender_info: Callable[[str], dict[str, Any]] | None = None,
        monotonic: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], float] = time.time,
        session: str | None = None,
    ) -> None:
        self._publish = publish
        self._sender_info = sender_info
        self._mono = monotonic
        self._wall = wall_clock
        self.session = session or secrets.token_urlsafe(8)[:10]
        self._entries: OrderedDict[str, _Entry] = OrderedDict()
        self._lock = threading.RLock()

    # -- reports ---------------------------------------------------------------------

    def coming(
        self, version: StateVersion, wire_bytes: int | None, mime: str | None, phase: str
    ) -> None:
        """The early signal: ``phase`` is ``sending`` (the author uploads) or ``forwarding``."""
        if phase not in (SENDING, FORWARDING):
            return
        self._move(version, phase, mime=mime, wire_bytes=wire_bytes, create=True)

    def writing(self, version: StateVersion, mime: str | None, size: int | None, kind: str | None = None) -> None:
        """This device has the clip and is putting it on the clipboard."""
        self._move(version, WRITING, mime=mime, size=size, kind=kind, create=True)

    def arrived(self, version: StateVersion, *, written: bool = True) -> None:
        """The clip is on the clipboard now. ``written`` is false when it already was there
        (a resend, or the hub's replay after a restart): the clipboard does not change."""
        self._move(version, ARRIVED, written=written, create=True)

    def failed(self, version: StateVersion, reason: str, *, create: bool = True) -> None:
        """It will not come (or not be used); ``reason`` says why (design section 4.5).
        ``create=False`` ends only an entry that is already shown (rule 5: a clip that is
        dropped on purpose never appears in the feed)."""
        self._move(version, FAILED, reason=reason, create=create)

    def tick(self) -> None:
        """Time out what waited too long, and forget what ended long ago."""
        now = self._mono()
        with self._lock:
            for entry in list(self._entries.values()):
                if entry.state in _FINAL or entry.state == TIMED_OUT:
                    continue
                if entry.deadline_mono is not None and now >= entry.deadline_mono:
                    self._set(entry, TIMED_OUT, reason="no_frame")
            for key in [
                k for k, e in self._entries.items()
                if e.ended_mono is not None and now - e.ended_mono > ENDED_KEEP_S * 10
            ]:
                del self._entries[key]

    # -- reading ---------------------------------------------------------------------

    def snapshot(self) -> list[dict[str, Any]]:
        """Entries in progress, plus those that ended in the last 60 s; at most 64, newest
        kept. Same shape as the event, without ``event``."""
        now = self._mono()
        with self._lock:
            listed = [
                e for e in self._entries.values()
                if e.ended_mono is None or now - e.ended_mono <= ENDED_KEEP_S
            ]
            listed = listed[-MAX_LISTED:]
            return [self._shape(e, with_event=False) for e in listed]

    def state_of(self, version: StateVersion) -> str | None:
        with self._lock:
            entry = self._entries.get(entry_id(version))
            return entry.state if entry is not None else None

    # -- internals -------------------------------------------------------------------

    def _sender(self, device_id: str) -> dict[str, Any]:
        info: dict[str, Any] = {}
        if self._sender_info is not None:
            try:
                info = dict(self._sender_info(device_id) or {})
            except Exception:  # noqa: BLE001 - a roster problem must not stop the feed
                info = {}
        return {
            "id": device_id,
            "name": info.get("name"),
            "kind": info.get("kind"),
            "color": info.get("color"),
        }

    def _deadline(self, entry: _Entry, state: str, now: float) -> float | None:
        mb = (entry.wire_bytes or 0) / 1_000_000
        if state == SENDING:
            wait = SENDING_BASE_S + SENDING_PER_MB_S * mb
        elif state == FORWARDING:
            wait = FORWARDING_BASE_S + FORWARDING_PER_MB_S * mb
        else:
            return None  # writing: the write's own retries decide (B66)
        return min(now + wait, entry.started_mono + MAX_TOTAL_S)

    def _move(
        self,
        version: StateVersion,
        state: str,
        *,
        create: bool,
        mime: str | None = None,
        wire_bytes: int | None = None,
        size: int | None = None,
        kind: str | None = None,
        reason: str | None = None,
        written: bool | None = None,
    ) -> None:
        key = entry_id(version)
        now = self._mono()
        now_ms = int(self._wall() * 1000)
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                if not create:
                    return
                entry = _Entry(
                    version=version,
                    sender=self._sender(version.author),
                    kind=kind or kind_of(mime),
                    mime=mime,
                    wire_bytes=wire_bytes,
                    state="",
                    started_ms=now_ms,
                    updated_ms=now_ms,
                    started_mono=now,
                )
                self._entries[key] = entry
                while len(self._entries) > _MAX_ENTRIES:
                    self._entries.popitem(last=False)
            elif entry.state in _FINAL:
                return  # final: a resend of an arrived clip, or a late report, makes no event
            elif entry.state == TIMED_OUT:
                if state == SENDING:
                    return  # an announce again changes nothing until the frame moves
                entry.extra["revived"] = True  # rule 1: the same tile comes back to life
            elif state in _RANK and entry.state in _RANK and _RANK[state] <= _RANK[entry.state]:
                return  # a state never goes back (rule 1)
            if state == ARRIVED and entry.extra.get("revived"):
                entry.late = True
            if mime is not None and (state == WRITING or entry.mime is None):
                entry.mime = mime
                entry.kind = kind or kind_of(mime)
            elif kind is not None:
                entry.kind = kind
            if wire_bytes is not None:
                entry.wire_bytes = wire_bytes
            if size is not None:
                entry.size = size
            if written is not None:
                entry.written = written
            self._set(entry, state, reason=reason, now=now, now_ms=now_ms)

    def _set(
        self,
        entry: _Entry,
        state: str,
        *,
        reason: str | None = None,
        now: float | None = None,
        now_ms: int | None = None,
    ) -> None:
        now = self._mono() if now is None else now
        entry.state = state
        entry.updated_ms = int(self._wall() * 1000) if now_ms is None else now_ms
        entry.reason = reason if state in (FAILED, TIMED_OUT) else None
        if state in _FINAL:
            entry.deadline_mono = None
            entry.ended_mono = now
        elif state == TIMED_OUT:
            entry.deadline_mono = None
            entry.ended_mono = None
        else:
            entry.deadline_mono = self._deadline(entry, state, now)
            entry.ended_mono = None
        self._publish(self._shape(entry, with_event=True))

    def _shape(self, entry: _Entry, *, with_event: bool) -> dict[str, Any]:
        deadline_ms = None
        if entry.deadline_mono is not None:
            deadline_ms = entry.updated_ms + int((entry.deadline_mono - self._mono()) * 1000)
        out: dict[str, Any] = {}
        if with_event:
            out["event"] = "incoming"
        out.update(
            {
                "v": FEED_VERSION,
                "session": self.session,
                "id": entry_id(entry.version),
                "from": dict(entry.sender),
                "order": [entry.version.wall_ms, entry.version.counter],
                "kind": entry.kind,
                "mime": entry.mime,
                "wire_bytes": entry.wire_bytes,
                "size": entry.size,
                "state": entry.state,
                "progress": None,
                "started": entry.started_ms,
                "updated": entry.updated_ms,
                "deadline": deadline_ms,
                "reason": entry.reason,
                "late": entry.late,
            }
        )
        if entry.state == ARRIVED:
            out["on_clipboard"] = True
            out["written"] = entry.written if entry.written is not None else True
        return out
