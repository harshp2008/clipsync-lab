"""Short "Syncing image..." notices for images that take a while (2026-12-18).

The sender announces an image on the mesh data channel just before the image
itself (see :func:`announce_bytes`).  The receiver starts a 1 s timer.  If the
image is on the clipboard before it fires, nothing is shown.  Otherwise a quiet
desktop notice says that an image is on its way, and it changes to "ready" (then
closes) when the image lands, or to "didn't arrive" after a timeout.  Small images
(under :data:`ANNOUNCE_MIN_BYTES`) are not announced: they always land well under
a second.  Failures that would otherwise be silent (an image too large to send or
to receive) get a notice too.  Text never gets a notice.

Nothing here logs or shows clipboard content: device names, types, sizes and times.
Undo: run the daemon with ``notify_images = false``; the announce is ignored by
receivers that do not know it (the phone's SyncState drops non-state frames).
"""

from __future__ import annotations

import json
import logging
import queue
import re
import subprocess
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Iterable

__all__ = [
    "ANNOUNCE_MIN_BYTES",
    "NOTICE_DELAY_S",
    "Announce",
    "DesktopNotifier",
    "ImageNotices",
    "announce_bytes",
    "parse_announce",
]

logger = logging.getLogger("clipsync.notices")

ANNOUNCE_TYPE = "incoming"
ANNOUNCE_MIN_BYTES = 256 * 1024
NOTICE_DELAY_S = 1.0
# How long a shown notice waits before saying the image did not arrive: at least
# MIN, else the time the image would take at SLOW_BYTES_PER_S, at most MAX.
TIMEOUT_MIN_S = 30.0
TIMEOUT_MAX_S = 300.0
SLOW_BYTES_PER_S = 60_000
READY_SHOWN_S = 2.0
_MAX_ANNOUNCE = 2048


@dataclass(frozen=True)
class Announce:
    """An announce frame: an image is on its way (content hash, type, size, sender)."""
    id: str  # the clip's content hash
    mime: str
    size: int
    name: str  # the sender's display name
    to: tuple[str, ...] | None

    def addressed_to(self, device_id: str) -> bool:
        """True if this announce is for ``device_id`` (no ``to`` list means everyone)."""
        return self.to is None or device_id in self.to


def announce_bytes(
    content_hash: str, mime: str, size: int, name: str, to: Iterable[str] | None
) -> bytes:
    """Encode an announce frame for the given clip."""
    body: dict[str, Any] = {
        "t": ANNOUNCE_TYPE,
        "v": 1,
        "id": content_hash,
        "mime": mime,
        "size": int(size),
        "name": name,
        "to": None if to is None else list(to),
    }
    return json.dumps(body, separators=(",", ":")).encode("utf-8")


def parse_announce(raw: bytes) -> Announce | None:
    """An :class:`Announce`, or ``None`` for anything else on the data channel."""
    if not raw or len(raw) > _MAX_ANNOUNCE or raw[:1] != b"{":
        return None
    try:
        body = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None
    if not isinstance(body, dict) or body.get("t") != ANNOUNCE_TYPE or body.get("v") != 1:
        return None
    cid, mime, size, name = body.get("id"), body.get("mime"), body.get("size"), body.get("name")
    to = body.get("to")
    if not isinstance(cid, str) or not (8 <= len(cid) <= 128):
        return None
    if not isinstance(mime, str) or not mime.startswith("image/") or len(mime) > 64:
        return None
    if isinstance(size, bool) or not isinstance(size, int) or size < 0:
        return None
    if not isinstance(name, str) or not name.strip():
        name = "another device"
    if to is not None:
        if not isinstance(to, list) or not all(isinstance(t, str) for t in to):
            return None
        to = tuple(to)
    return Announce(cid, mime, size, name.strip()[:40], to)


def _mb(size: int) -> str:
    return f"{size / 1_000_000:.1f} MB" if size >= 100_000 else f"{max(size // 1000, 1)} KB"


def _kind(mime: str) -> str:
    return mime.split("/", 1)[-1].upper()


def _gvariant_str(text: str) -> str:
    return "'" + text.replace("\\", "\\\\").replace("'", "\\'") + "'"


class DesktopNotifier:
    """Desktop notices through ``gdbus`` (freedesktop Notifications).

    Calls run on one worker thread, in order, so a slow notification daemon never
    holds up clipboard sync.  ``show`` returns at once; the id it hands back is the
    caller's handle, mapped to the server id when the call finishes.
    """

    def __init__(self, runner: Callable[[list[str]], str] | None = None) -> None:
        self._runner = runner or self._run
        self._jobs: queue.Queue = queue.Queue()
        self._ids: dict[int, int] = {}
        self._next = 1
        self._lock = threading.Lock()
        self._thread = threading.Thread(target=self._work, name="clipsync-notices", daemon=True)
        self._thread.start()

    @staticmethod
    def _run(argv: list[str]) -> str:
        done = subprocess.run(argv, capture_output=True, timeout=3.0, check=False)
        return done.stdout.decode("utf-8", "replace")

    def show(self, summary: str, body: str = "", *, handle: int | None = None,
             expire_ms: int = -1) -> int:
        """Show or replace a desktop notice; return its handle for ``close``."""
        with self._lock:
            if handle is None:
                handle = self._next
                self._next += 1
        self._jobs.put(("show", handle, summary, body, expire_ms))
        return handle

    def close(self, handle: int) -> None:
        """Close the notice with this handle (queued, never blocks)."""
        self._jobs.put(("close", handle, "", "", 0))

    def flush(self, timeout: float = 5.0) -> None:
        """Wait until the queued calls ran (tests)."""
        done = threading.Event()
        self._jobs.put(("mark", 0, "", "", 0, done))
        done.wait(timeout)

    def _work(self) -> None:  # pragma: no cover - exercised through flush()
        while True:
            job = self._jobs.get()
            kind = job[0]
            try:
                if kind == "mark":
                    job[5].set()
                elif kind == "show":
                    self._do_show(*job[1:5])
                elif kind == "close":
                    self._do_close(job[1])
            except Exception as exc:  # noqa: BLE001 - a notice must never break sync
                logger.debug("notice failed: %s", type(exc).__name__)

    def _do_show(self, handle: int, summary: str, body: str, expire_ms: int) -> None:
        replaces = self._ids.get(handle, 0)
        hints = "{'transient': <true>, 'urgency': <byte 1>, 'category': <'transfer'>}"
        argv = [
            "gdbus", "call", "--session",
            "--dest", "org.freedesktop.Notifications",
            "--object-path", "/org/freedesktop/Notifications",
            "--method", "org.freedesktop.Notifications.Notify",
            "'clipsync'", str(replaces), "'image-x-generic'",
            _gvariant_str(summary), _gvariant_str(body), "[]", hints, str(int(expire_ms)),
        ]
        out = self._runner(argv)
        found = re.search(r"uint32\s+(\d+)", out)
        if found:
            self._ids[handle] = int(found.group(1))

    def _do_close(self, handle: int) -> None:
        server_id = self._ids.pop(handle, None)
        if server_id is None:
            return
        self._runner([
            "gdbus", "call", "--session",
            "--dest", "org.freedesktop.Notifications",
            "--object-path", "/org/freedesktop/Notifications",
            "--method", "org.freedesktop.Notifications.CloseNotification", str(server_id),
        ])


class _Pending:
    __slots__ = ("info", "started", "handle", "timer", "timeout")

    def __init__(self, info: Announce, started: float) -> None:
        self.info = info
        self.started = started
        self.handle: int | None = None
        self.timer: Any = None
        self.timeout: Any = None


class ImageNotices:
    """Decides when a notice shows; :class:`DesktopNotifier` (or a fake) shows it."""

    def __init__(
        self,
        notifier: Any,
        device_id: str,
        *,
        delay: float = NOTICE_DELAY_S,
        clock: Callable[[], float] = time.monotonic,
        timer: Callable[[float, Callable[[], None]], Any] | None = None,
    ) -> None:
        self._notifier = notifier
        self._device_id = device_id
        self._delay = delay
        self._clock = clock
        self._timer = timer or self._thread_timer
        self._lock = threading.Lock()
        self._pending: dict[str, _Pending] = {}

    @staticmethod
    def _thread_timer(seconds: float, fn: Callable[[], None]) -> Any:
        t = threading.Timer(seconds, fn)
        t.daemon = True
        t.start()
        return t

    @staticmethod
    def _cancel(t: Any) -> None:
        if t is not None and hasattr(t, "cancel"):
            t.cancel()

    # -- events ----------------------------------------------------------------
    def incoming(self, info: Announce) -> None:
        """An image is on its way here (from the data channel thread)."""
        if not info.addressed_to(self._device_id):
            return
        with self._lock:
            old = self._pending.pop(info.id, None)
            if old is not None:
                self._cancel(old.timer)
                self._cancel(old.timeout)
            pending = _Pending(info, self._clock())
            if old is not None and old.handle is not None:
                pending.handle = old.handle
            self._pending[info.id] = pending
            pending.timer = self._timer(self._delay, lambda: self._still_waiting(info.id))
        logger.info("image announced: %s %d bytes from %s", info.mime, info.size, info.name)

    def arrived(self, content_hash: str) -> None:
        """The image is on the clipboard (engine thread)."""
        with self._lock:
            pending = self._pending.pop(content_hash, None)
        if pending is None:
            return
        self._cancel(pending.timer)
        self._cancel(pending.timeout)
        elapsed = self._clock() - pending.started
        logger.info(
            "image applied: %s %d bytes %.2f s after its announce",
            pending.info.mime, pending.info.size, elapsed,
        )
        if pending.handle is not None:
            self._notifier.show(
                f"Image from {pending.info.name} is ready to paste",
                f"{_mb(pending.info.size)} {_kind(pending.info.mime)}",
                handle=pending.handle,
                expire_ms=int(READY_SHOWN_S * 1000),
            )
            self._timer(READY_SHOWN_S + 0.5, lambda h=pending.handle: self._notifier.close(h))

    def failed(self, summary: str, body: str = "", content_hash: str | None = None) -> None:
        """Something that would otherwise go unseen (too large, refused).

        Review S1 (2026-12-18 fix run): the failure ends the wait for the announced
        image, so it replaces the "Syncing image…" notice instead of leaving it to say
        "didn't arrive" minutes later.  With ``content_hash`` only that image's wait
        ends; without one (the frame could not be read) every wait ends, since the
        failed frame is most likely the one being waited for.
        """
        logger.warning("%s %s", summary, body)
        ended = self._end_waits(content_hash)
        handle = next((p.handle for p in ended if p.handle is not None), None)
        self._notifier.show(summary, body, handle=handle, expire_ms=6000)

    def dropped(self, content_hash: str) -> None:
        """An announced image was dropped on purpose (stale, a duplicate, receive off).

        Ends its wait quietly and closes its "Syncing image…" notice if one shows.
        """
        for pending in self._end_waits(content_hash):
            if pending.handle is not None:
                self._notifier.close(pending.handle)

    def _end_waits(self, content_hash: str | None) -> list[_Pending]:
        with self._lock:
            if content_hash is None:
                ended = list(self._pending.values())
                self._pending.clear()
            else:
                one = self._pending.pop(content_hash, None)
                ended = [] if one is None else [one]
        for pending in ended:
            self._cancel(pending.timer)
            self._cancel(pending.timeout)
        return ended

    # -- timers ------------------------------------------------------------------
    def _still_waiting(self, cid: str) -> None:
        with self._lock:
            pending = self._pending.get(cid)
            if pending is None:
                return
            info = pending.info
            pending.handle = self._notifier.show(
                f"Syncing image from {info.name}…",
                f"{_mb(info.size)} {_kind(info.mime)}",
                handle=pending.handle,
            )
            wait = min(TIMEOUT_MAX_S, max(TIMEOUT_MIN_S, info.size / SLOW_BYTES_PER_S))
            pending.timeout = self._timer(wait, lambda: self._gave_up(cid))

    def _gave_up(self, cid: str) -> None:
        with self._lock:
            pending = self._pending.pop(cid, None)
        if pending is None or pending.handle is None:
            return
        logger.warning(
            "image announced but not received: %s %d bytes from %s",
            pending.info.mime, pending.info.size, pending.info.name,
        )
        self._notifier.show(
            f"Image from {pending.info.name} didn't arrive",
            "Copy it again to retry.",
            handle=pending.handle,
            expire_ms=8000,
        )
