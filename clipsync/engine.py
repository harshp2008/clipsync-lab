"""Two-way sync engine.

Ties a :class:`~clipsync.clipboard.ClipboardBackend` to a
:class:`~clipsync.transport.Transport` and moves payloads in both directions without
echo loops, duplicate writes, or regression from out-of-order/duplicated frames.

Invariants
----------
* After applying a remote payload the local clipboard holds exactly that payload, so
  the next local read sees ``_last_local_hash`` and cannot re-send it (echo break).
* Frames from our own ``device_id`` are dropped (loopback defence).
* Per origin, an applied ``seq`` never goes backwards; stale frames are dropped.
* A frame is applied at most once (``msg_id`` dedup) and identical content already on
  the clipboard is not written again.
* Frames that fail to send stay at the front of the outbox and are retried on the next
  poll, so a reconnect (or transient transport error) loses nothing.

Re-copy rules (``repeat_suppression``)
--------------------------------------
Copying always syncs, even an old item again.  A changed clipboard is *not* sent when:

* ``exact`` (default): it equals the group's current value (nothing to sync), or an
  armed :meth:`SyncEngine.arm_ignore_next` is still inside its window (a clipboard
  manager pasting an old item);
* ``memory``: as ``exact``, or its hash is among the last ``memory_size`` seen;
* ``off``: neither; only the echo prevention above applies.

:meth:`SyncEngine.send_now` bypasses all of them.

What was on the clipboard before the start is not a copy (B68).  When the transport can
tell whether the group has a clip (``group_has_clip``), it is sent only if the group has
none; otherwise the group's clip wins and the next change here is the first one sent.

Routing rules and pause (``clipsync/rules.py``)
-----------------------------------------------
With a :class:`~clipsync.rules.Rules` object the engine also: sends nothing and ignores
everything incoming while paused (a clipboard change made while paused is never sent,
not even after the pause ends); drops a received clip whose sender has ``receive_from``
off, whatever the hub did; and addresses a sent clip (``to``) to the known devices whose
``send_to`` is on, when at least one is off.
"""

from __future__ import annotations

import logging
import time
from collections import OrderedDict, deque
from dataclasses import dataclass
from typing import Any, Callable, Deque, Iterable

from .clipboard import CLIPBOARD_FAILURES, ClipboardBackend
from .crypto import Codec, CryptoError
from .notices import ANNOUNCE_MIN_BYTES, announce_bytes
from .rules import Rules
from .protocol import (
    ClipMessage,
    ClipPayload,
    PayloadTooLarge,
    ValidationError,
    decode_frame,
    encode_frame,
)
from .transport import FrameTooLarge, Transport, TransportError

__all__ = ["REPEAT_SUPPRESSION_MODES", "SyncEngine", "SyncStats"]

# Content-free lines only: never a payload, its repr or its hash.
logger = logging.getLogger("clipsync.engine")

_MAX_DEVICE_ID = 128
REPEAT_SUPPRESSION_MODES = ("exact", "memory", "off")
# A received clip that could not be put on the clipboard is tried again after these waits
# (seconds), then given up. Nobody sends it again, so one failed write lost it (B66).
WRITE_RETRY_S = (1.0, 2.0, 4.0, 8.0, 16.0)


@dataclass
class SyncStats:
    """Counters for one :meth:`SyncEngine.poll_once` call (cumulative per call).

    In relay mode, ``sent`` counts frames handed to the transport relay.
    In state channel mode, ``sent`` counts frames published to the channel.
    """

    sent: int = 0
    received: int = 0
    applied: int = 0
    dropped_loop: int = 0
    dropped_dup: int = 0
    dropped_stale: int = 0
    dropped_invalid: int = 0
    rejected_too_large: int = 0
    send_errors: int = 0
    recv_errors: int = 0
    clipboard_errors: int = 0
    queued: int = 0
    suppressed: int = 0
    dropped_rule: int = 0  # receive_from off for the sender
    dropped_paused: int = 0  # received while paused


class _Frame(bytes):
    """An outbox frame that remembers its content type, for the status feed."""

    mime: str | None = None
    # 2026-12-18: for the image announce (see clipsync.notices).
    content_hash: str | None = None
    size: int = 0


class SyncEngine:
    """Push local clipboard changes out, apply remote ones in, safely."""

    def __init__(
        self,
        device_id: str,
        clipboard: ClipboardBackend,
        transport: Transport,
        codec: Codec | None = None,
        *,
        seen_capacity: int = 512,
        max_outbox: int = 64,
        clock: Callable[[], float] = time.time,
        seq_base: int | None = None,
        repeat_suppression: str = "exact",
        ignore_next_window: float = 3.0,
        memory_size: int = 1000,
        monotonic: Callable[[], float] = time.monotonic,
        rules: Rules | None = None,
        known_ids: Callable[[], Iterable[str]] | None = None,
        notices: Any = None,
        display_name: str | None = None,
        incoming: Any = None,
    ) -> None:
        if not isinstance(device_id, str) or not device_id.strip():
            raise ValueError("device_id must be a non-empty string")
        if len(device_id) > _MAX_DEVICE_ID:
            raise ValueError(f"device_id must be at most {_MAX_DEVICE_ID} chars")
        if seen_capacity < 1:
            raise ValueError("seen_capacity must be >= 1")
        if max_outbox < 1:
            raise ValueError("max_outbox must be >= 1")
        if repeat_suppression not in REPEAT_SUPPRESSION_MODES:
            raise ValueError(f"repeat_suppression must be one of {REPEAT_SUPPRESSION_MODES}")
        if not ignore_next_window > 0:
            raise ValueError("ignore_next_window must be positive")
        if memory_size < 1:
            raise ValueError("memory_size must be >= 1")

        self.device_id = device_id
        self.rules = rules
        self._known_ids = known_ids
        self._clipboard = clipboard
        self._transport = transport
        self._codec = codec
        self._clock = clock
        self._seen_capacity = seen_capacity
        self._max_outbox = max_outbox

        # msg_id -> time first seen; OrderedDict as a bounded LRU-ish set.
        self._seen_ids: OrderedDict[str, float] = OrderedDict()
        self._last_seq: dict[str, int] = {}
        # What this device's clipboard was last seen to hold (change and echo
        # detection) and the group's current value (last sent or received).  They
        # differ after a suppressed change.
        self._last_local_hash: str | None = None
        self._current_hash: str | None = None
        self.repeat_suppression = repeat_suppression
        self.ignore_next_window = float(ignore_next_window)
        self._memory_size = memory_size
        # Content hashes seen, newest last; filled in "memory" mode only, never on disk.
        self._memory: OrderedDict[str, None] = OrderedDict()
        self._monotonic = monotonic
        self._ignore_until: float | None = None
        # The received clip whose write failed (message, frame as received), if any.
        self._unwritten: tuple[ClipMessage, bytes] | None = None
        self._write_failures = 0
        self._write_due = 0.0
        # B68: until the first look at the clipboard, and what it held then while it is
        # not known whether the group has a clip.
        self._starting = getattr(transport, "group_has_clip", None) is not None
        self._startup: tuple[ClipPayload, str] | None = None
        self.last_clipboard_error: str | None = None
        self._outbox: Deque[bytes] = deque()
        self._seq_gaps = 0
        self._overflow_dropped = 0
        self._next_seq = int(seq_base) if seq_base is not None else int(clock() * 1000)
        # 2026-12-18: 'Syncing image...' notices and the announce that drives them.
        self._notices = notices
        self._display_name = display_name or device_id
        self._last_read_failure: str | None = None
        # The incoming feed (clipsync.incoming, through the daemon): writing, arrived and
        # failed for each received clip. Called with the frame as received.
        self._incoming = incoming

    # -- public API -----------------------------------------------------------
    def poll_once(self) -> SyncStats:
        """Flush pending sends, receive/apply everything available, then send local."""
        stats = SyncStats()
        self.last_clipboard_error = None
        self.flush_outbox(stats)
        frames: list[bytes]
        try:
            frames = self._transport.recv()
        except TransportError:
            stats.recv_errors += 1
            frames = []
        for frame in frames:
            stats.received += 1
            self._handle_frame(frame, stats)
        self._read_local(stats)
        self._settle_startup(stats)
        self._retry_write(stats)
        self.flush_outbox(stats)
        stats.queued = len(self._outbox)
        return stats

    def flush_outbox(self, stats: SyncStats | None = None) -> int:
        """Try to send queued frames in order; stop at the first transport error."""
        stats = stats if stats is not None else SyncStats()
        if self._paused():
            stats.queued = len(self._outbox)
            return 0
        while self._outbox:
            frame = self._outbox[0]
            to = self._targets()
            if to is not None and not to:
                # Every known device is switched off for sending: nobody gets this clip.
                self._outbox.popleft()
                stats.suppressed += 1
                logger.info("clipboard change not sent: sending is off for every known device")
                continue
            self._announce(frame, to)
            try:
                self._send(frame, to)
            except FrameTooLarge:
                self._outbox.popleft()
                stats.rejected_too_large += 1
                if getattr(frame, "mime", None) and str(frame.mime).startswith("image/"):
                    self._notify_failed(
                        "Image not sent",
                        f"It is {getattr(frame, 'size', 0) / 1_000_000:.1f} MB, too large to sync.",
                    )
                continue
            except TransportError:
                stats.send_errors += 1
                break
            self._outbox.popleft()
            stats.sent += 1
        stats.queued = len(self._outbox)
        return stats.sent

    def _paused(self) -> bool:
        return self.rules is not None and self.rules.paused

    def _targets(self) -> list[str] | None:
        """The ``to`` list for a clip being sent now; ``None`` means everyone."""
        if self.rules is None:
            return None
        known = [i for i in (self._known_ids() if self._known_ids else ()) if i != self.device_id]
        return self.rules.send_targets(known)

    def _announce(self, frame: bytes, to: list[str] | None) -> None:
        """Tell receivers a big image is coming, so a slow one can show a notice."""
        announce = getattr(self._transport, "announce", None)
        cid = getattr(frame, "content_hash", None)
        mime = getattr(frame, "mime", None) or ""
        size = getattr(frame, "size", 0)
        if announce is None or cid is None or not mime.startswith("image/"):
            return
        if size < ANNOUNCE_MIN_BYTES:
            return
        try:
            announce(announce_bytes(cid, mime, size, self._display_name, to))
        except Exception as exc:  # noqa: BLE001 - the announce is best effort
            logger.debug("image announce not sent: %s", type(exc).__name__)

    def _notify_failed(
        self, summary: str, body: str = "", content_hash: str | None = None
    ) -> None:
        if self._notices is not None:
            try:
                self._notices.failed(summary, body, content_hash=content_hash)
            except Exception:  # noqa: BLE001
                pass

    def _notify_dropped(self, content_hash: str) -> None:
        # Review S1: a frame dropped on purpose ends its "Syncing image..." wait.
        dropped = getattr(self._notices, "dropped", None)
        if dropped is not None:
            try:
                dropped(content_hash)
            except Exception:  # noqa: BLE001
                pass

    def _report(self, what: str, frame: bytes, *args: Any, **kwargs: Any) -> None:
        """Tell the incoming feed what became of a received clip (best effort)."""
        if self._incoming is None:
            return
        method = getattr(self._incoming, what, None)
        if method is None:
            return
        try:
            method(frame, *args, **kwargs)
        except Exception:  # noqa: BLE001 - the feed must never break sync
            logger.debug("incoming feed report failed")

    def _notify_arrived(self, content_hash: str) -> None:
        if self._notices is not None:
            try:
                self._notices.arrived(content_hash)
            except Exception:  # noqa: BLE001
                pass

    def _send(self, frame: bytes, to: list[str] | None) -> None:
        # Only a transport that can address a clip takes ``to``; others send to everyone.
        if getattr(self._transport, "accepts_meta", False):
            self._transport.send(frame, to=to, mime=getattr(frame, "mime", None))  # type: ignore[call-arg]
        else:
            self._transport.send(frame)

    def clear_outbox(self) -> int:
        """Forget clips that are queued but not sent yet (used when pausing)."""
        self._startup = None
        dropped = len(self._outbox)
        self._outbox.clear()
        return dropped

    def arm_ignore_next(self, *, flush: bool = True) -> None:
        """Do not send the next clipboard change, if it comes within the window.

        A copy made before this call but not yet polled is sent first, so it cannot
        use up the suppression.  ``flush=False`` leaves the outbox queued.
        """
        self._read_local(SyncStats())
        if flush:
            self.flush_outbox()
        if self.repeat_suppression != "off":
            self._ignore_until = self._monotonic() + self.ignore_next_window

    def send_now(self) -> str:
        """Send what is on the clipboard, whatever the suppression rules say.

        Returns ``"sent"``, ``"empty"``, ``"read_error"``,
        ``"too_large"``, ``"paused"`` or ``"queued"`` (the transport refused; it is retried).
        """
        if self._paused():
            return "paused"
        try:
            payload = self._clipboard.read()
        except PayloadTooLarge:
            return "too_large"
        except CLIPBOARD_FAILURES:
            return "read_error"
        if payload is None:
            return "empty"
        content_hash = payload.content_hash()
        self._starting = False
        self._enqueue(payload, content_hash)
        stats = SyncStats()
        self.flush_outbox(stats)
        if stats.rejected_too_large:
            return "too_large"
        return "queued" if self._outbox else "sent"

    def state_summary(self) -> dict:
        return {
            "device_id": self.device_id,
            "last_seq": dict(self._last_seq),
            "seen_ids": len(self._seen_ids),
            "outbox": len(self._outbox),
            "last_local_hash": self._last_local_hash,
            "seq_gaps": self._seq_gaps,
            "overflow_dropped": self._overflow_dropped,
        }

    # -- receive path ---------------------------------------------------------
    def _handle_frame(self, frame: bytes, stats: SyncStats) -> None:
        received = frame
        if self._paused():
            stats.dropped_paused += 1
            self._report("failed", received, "paused", create=False)
            return
        if self._codec is not None:
            try:
                frame = self._codec.decrypt(frame)
            except CryptoError:
                stats.dropped_invalid += 1
                self._report("failed", received, "undecryptable")
                return
        try:
            msg = decode_frame(frame)
        except PayloadTooLarge:
            stats.rejected_too_large += 1
            self._notify_failed("A copied item was too large to receive")
            self._report("failed", received, "too_large")
            return
        except ValidationError:
            stats.dropped_invalid += 1
            self._report("failed", received, "invalid")
            return

        if msg.origin == self.device_id:
            stats.dropped_loop += 1
            return

        if self.rules is not None and not self.rules.receive_allowed(msg.origin):
            # Receiving from this device is off: dropped here, whatever the hub forwarded.
            stats.dropped_rule += 1
            self._notify_dropped(msg.content_hash)
            self._report("failed", received, "receive_off", create=False)
            return

        last = self._last_seq.get(msg.origin)
        if last is not None and msg.seq <= last:
            stats.dropped_stale += 1
            self._notify_dropped(msg.content_hash)
            self._report("failed", received, "superseded")
            return

        if msg.msg_id in self._seen_ids:
            self._advance_seq(msg.origin, msg.seq)
            stats.dropped_dup += 1
            self._confirm(received)
            # Seen means it was written here before: a re-announced resend is ready.
            self._notify_arrived(msg.content_hash)
            self._report("arrived", received, written=False)
            return

        # The group's current value now, even if writing it here fails.
        self._current_hash = msg.content_hash
        self._remember(msg.content_hash)
        if self._unwritten is not None:
            # A newer clip came while the older one still waited for its write.
            self._report("failed", self._unwritten[1], "superseded")
        self._unwritten = None

        if msg.content_hash == self._last_local_hash:
            # Already on the clipboard: no write, no flicker, but the seq is consumed.
            self._advance_seq(msg.origin, msg.seq)
            self._mark_seen(msg.msg_id)
            stats.dropped_dup += 1
            self._confirm(received)
            self._notify_arrived(msg.content_hash)
            self._report("arrived", received, written=False)
            return

        self._report("writing", received, msg.payload)
        try:
            self._clipboard.write(msg.payload)
        except CLIPBOARD_FAILURES as exc:
            # A backend failure is expected at run time (locked session, clipboard
            # manager restart, missing display): count it and keep the poll loop
            # alive instead of letting it kill the daemon.
            self.last_clipboard_error = f"write: {exc}"
            stats.dropped_invalid += 1
            stats.clipboard_errors += 1
            if msg.payload.kind == "image":
                self._notify_failed(
                    "A synced image couldn't be put on the clipboard",
                    content_hash=msg.content_hash,
                )
            self._unwritten = (msg, received)
            self._write_failures = 0
            self._write_due = self._monotonic() + WRITE_RETRY_S[0]
            return
        self._written(msg, received, stats)

    def _written(self, msg: ClipMessage, received: bytes, stats: SyncStats) -> None:
        """The received clip is on the clipboard now."""
        last = self._last_seq.get(msg.origin)
        if last is not None and msg.seq > last + 1:
            self._seq_gaps += 1
        self._advance_seq(msg.origin, msg.seq)
        self._mark_seen(msg.msg_id)
        self._last_local_hash = msg.content_hash
        stats.applied += 1
        self._confirm(received)
        self._notify_arrived(msg.content_hash)
        self._report("arrived", received, written=True)

    def _retry_write(self, stats: SyncStats) -> None:
        """Try the received clip whose write failed again, when due (B66).

        Runs after the local read, which forgets it when something was copied here
        meanwhile: that copy is newer.
        """
        if self._unwritten is None or self._monotonic() < self._write_due:
            return
        msg, received = self._unwritten
        if self._paused():
            self._unwritten = None
            self._report("failed", received, "paused")
            return
        try:
            self._clipboard.write(msg.payload)
        except CLIPBOARD_FAILURES:
            # Not counted as a clipboard error: that would slow the poll loop down.
            self._write_failures += 1
            if self._write_failures >= len(WRITE_RETRY_S):
                self._unwritten = None
                logger.warning("a received clip could not be put on the clipboard; giving up")
                self._report("failed", received, "write_failed")
            else:
                self._write_due = self._monotonic() + WRITE_RETRY_S[self._write_failures]
            return
        self._unwritten = None
        self._written(msg, received, stats)

    def _confirm(self, frame: bytes) -> None:
        """The clip is on the clipboard: tell a transport that can tell its author."""
        ack = getattr(self._transport, "ack", None)
        if ack is not None:
            ack(frame)

    # -- send path ------------------------------------------------------------
    def _read_local(self, stats: SyncStats) -> None:
        try:
            payload = self._clipboard.read()
        except CLIPBOARD_FAILURES + (PayloadTooLarge,) as exc:
            # PayloadTooLarge is the backend rejecting an oversized clipboard; it is
            # a read failure like any other, not a daemon exit.
            self.last_clipboard_error = f"read: {exc}"
            stats.dropped_invalid += 1
            stats.clipboard_errors += 1
            if isinstance(exc, PayloadTooLarge) and self._last_read_failure != str(exc):
                # Once per distinct failure: the poll loop reads several times a second.
                self._notify_failed("Copied item not synced", "It is too large to sync.")
            self._last_read_failure = str(exc)
            return
        self._last_read_failure = None
        starting, self._starting = self._starting, False
        if payload is None:
            return
        content_hash = payload.content_hash()
        if content_hash == self._last_local_hash:
            return  # unchanged, or the echo of a payload we just applied

        if starting and self._last_local_hash is None and not self._paused():
            # Here before the start: not a copy, so not newer than what the group has.
            self._last_local_hash = content_hash
            self._startup = (payload, content_hash)
            return
        self._startup = None  # changed since

        unwritten, self._unwritten = self._unwritten, None
        if (
            unwritten is not None
            and self.repeat_suppression != "off"
            and content_hash == unwritten[0].content_hash
        ):
            # The write that reported a failure did get through after all.
            self._written(*unwritten, stats)
            return
        if unwritten is not None:
            # Something was copied here meanwhile: that copy is newer.
            self._report("failed", unwritten[1], "superseded")

        if self._paused():
            # Seen, never sent: not now and not when the pause ends.
            self._last_local_hash = content_hash
            stats.suppressed += 1
            logger.info("clipboard change not sent: paused")
            return

        reason = self._suppression(content_hash)
        if reason is not None:
            self._last_local_hash = content_hash
            self._remember(content_hash)
            stats.suppressed += 1
            logger.info("clipboard change not sent: %s", reason)
            return
        self._enqueue(payload, content_hash)

    def _settle_startup(self, stats: SyncStats) -> None:
        """Send or forget what was on the clipboard at the start, once that is decided (B68)."""
        if self._startup is None:
            return
        payload, content_hash = self._startup
        if self._paused():
            self._startup = None
            return
        has_clip = self._transport.group_has_clip()  # type: ignore[attr-defined]
        if has_clip is None:
            return  # ask again at the next poll
        self._startup = None
        if has_clip:
            self._remember(content_hash)
            stats.suppressed += 1
            logger.info("clipboard at the start not sent: the group already has a clip")
            return
        self._enqueue(payload, content_hash)

    def _suppression(self, content_hash: str) -> str | None:
        """Why a changed clipboard is not to be sent, or ``None`` to send it."""
        until, self._ignore_until = self._ignore_until, None
        if self.repeat_suppression == "off":
            return None
        # First, so that the paste always uses the arm up.
        if until is not None and self._monotonic() <= until:
            return "ignore-next"
        if content_hash == self._current_hash:
            return "same as the current item"
        if content_hash in self._memory:
            return "seen before (memory mode)"
        return None

    def _enqueue(self, payload: ClipPayload, content_hash: str) -> None:
        msg = ClipMessage(origin=self.device_id, seq=self._next_seq, payload=payload)
        self._next_seq += 1
        frame = encode_frame(msg)
        if self._codec is not None:
            frame = self._codec.encrypt(frame)
        tagged = _Frame(frame)
        tagged.mime = payload.mime
        tagged.content_hash = content_hash
        tagged.size = len(payload.data) if payload.data is not None else 0
        frame = tagged
        if len(self._outbox) >= self._max_outbox:
            self._outbox.popleft()
            self._overflow_dropped += 1
        self._outbox.append(frame)
        self._startup = None
        self._last_local_hash = content_hash
        self._current_hash = content_hash
        self._remember(content_hash)
        self._mark_seen(msg.msg_id)

    # -- helpers --------------------------------------------------------------
    def _advance_seq(self, origin: str, seq: int) -> None:
        current = self._last_seq.get(origin)
        if current is None or seq > current:
            self._last_seq[origin] = seq

    def _remember(self, content_hash: str) -> None:
        if self.repeat_suppression != "memory":
            return
        self._memory[content_hash] = None
        self._memory.move_to_end(content_hash)
        while len(self._memory) > self._memory_size:
            self._memory.popitem(last=False)

    def _mark_seen(self, msg_id: str) -> None:
        self._seen_ids[msg_id] = self._clock()
        self._seen_ids.move_to_end(msg_id)
        while len(self._seen_ids) > self._seen_capacity:
            self._seen_ids.popitem(last=False)
