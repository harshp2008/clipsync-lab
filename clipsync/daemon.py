"""Clipboard daemon loop and CLI entry point.

Connects a clipboard backend to a transport relay and runs the sync loop.
"""

from __future__ import annotations

import signal
import threading
from typing import Any

# Until a handler is installed, SIGTERM kills the process (exit -15). The imports
# below can take seconds on a busy or small machine, so when run as a program,
# note an early stop request first and let main() honour it.
_early_stop = threading.Event()


def _note_early_stop(_signum: int, _frame: Any) -> None:
    _early_stop.set()


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, _note_early_stop)

import argparse
from dataclasses import dataclass
import dataclasses
import json
import logging
import math
from pathlib import Path
import random
import sys
import time
from typing import Callable, Mapping, Sequence

from meshcore.addressing import PortInUseError, default_state_dir

from .clipboard import (
    CLIPBOARD_FAILURES,
    ClipboardBackend,
    FileClipboardBackend,
    WlClipboardBackend,
    XclipClipboardBackend,
    backend_unavailable_reason,
    is_local_file_list,
    resolve_clipboard_backend,
)
from .config import ConfigError, DaemonConfig, ensure_no_placeholders, load_config
from .control import (
    COMMANDS,
    EXIT_NOTHING_TO_SEND,
    EXIT_OK,
    EXIT_OTHER,
    ControlServer,
    run_cli,
    socket_path,
)
from .crypto import Codec, FernetCodec
from .engine import SyncEngine, SyncStats
from .imagefit import LEGACY_IMAGE_BYTES, MESH_IMAGE_BYTES
from .incoming import FEED_VERSION as INCOMING_FEED_VERSION, IncomingFeed
from .protocol import MAX_IMAGE_BYTES
from .relay_transport import RelayTransport
from .rules import DIRECTIONS, RULES_FILE, Rules, RulesError
from .status import StatusFeed, decorate_devices, now_ms
from .transport import Transport, TransportError

__all__ = [
    "BackoffPolicy",
    "ClipboardDaemon",
    "build_clipboard",
    "build_codec",
    "build_transport",
    "check_clipboard_backend",
    "main",
    "wait_or_stop",
]

logger = logging.getLogger("clipsync.daemon")

# A listen port is taken: retrying cannot help, so deploy/ units do not restart.
EXIT_PORT_IN_USE = 3


@dataclass(frozen=True, slots=True)
class BackoffPolicy:
    """Capped exponential backoff with configurable jitter."""

    base: float = 0.2
    max_delay: float = 30.0
    jitter: float = 0.5

    def __post_init__(self) -> None:
        if isinstance(self.base, bool) or not isinstance(self.base, (int, float)):
            raise ValueError(f"base must be a number, got {self.base!r}")
        if math.isnan(self.base) or math.isinf(self.base) or self.base <= 0:
            raise ValueError(f"base must be a positive finite number, got {self.base!r}")

        if isinstance(self.max_delay, bool) or not isinstance(self.max_delay, (int, float)):
            raise ValueError(f"max_delay must be a number, got {self.max_delay!r}")
        if math.isnan(self.max_delay) or math.isinf(self.max_delay) or self.max_delay < self.base:
            raise ValueError(
                f"max_delay must be >= base and finite, got max_delay={self.max_delay!r}, base={self.base!r}"
            )

        if isinstance(self.jitter, bool) or not isinstance(self.jitter, (int, float)):
            raise ValueError(f"jitter must be a number, got {self.jitter!r}")
        if math.isnan(self.jitter) or math.isinf(self.jitter) or not (0.0 <= self.jitter <= 1.0):
            raise ValueError(f"jitter must be between 0.0 and 1.0, got {self.jitter!r}")

    def delay(self, attempt: int, *, rand: Callable[[], float] = random.random) -> float:
        """Compute delay for a given attempt index (0-based)."""
        if isinstance(attempt, bool) or not isinstance(attempt, int) or attempt < 0:
            raise ValueError(f"attempt must be a non-negative int, got {attempt!r}")

        if attempt >= 64:
            raw = float(self.max_delay)
        else:
            raw = min(float(self.max_delay), float(self.base) * (2.0 ** attempt))

        r = min(1.0, max(0.0, float(rand())))
        factor = 1.0 - self.jitter + 2.0 * self.jitter * r
        return min(float(self.max_delay), raw * factor)


def wait_or_stop(
    stop_event: threading.Event | None,
    delay: float,
    sleep: Callable[[float], None] = time.sleep,
    *,
    slice_seconds: float = 0.05,
) -> bool:
    """Sleep for delay seconds or until stop_event is set.

    Returns True if stopped, False if full delay elapsed.
    """
    if delay < 0:
        delay = 0.0

    if stop_event is None:
        sleep(delay)
        return False

    if stop_event.is_set():
        return True

    if slice_seconds <= 0:
        slice_seconds = 0.05

    remaining = delay
    while remaining > 1e-9:
        if stop_event.is_set():
            return True
        step = min(remaining, slice_seconds)
        sleep(step)
        remaining -= step
        if stop_event.is_set():
            return True

    return False


class _IncomingReports:
    """What the engine tells about a received frame, turned into incoming-feed entries.

    Only frames that know their clip version (the mesh transport's) make entries."""

    def __init__(self, feed: IncomingFeed) -> None:
        self._feed = feed

    @staticmethod
    def _version(frame: bytes) -> Any:
        return getattr(frame, "version", None)

    def writing(self, frame: bytes, payload: Any) -> None:
        version = self._version(frame)
        if version is None:
            return
        data = payload.data if payload.kind == "image" else (payload.text or "").encode("utf-8")
        kind = payload.kind
        if payload.mime == "text/uri-list" and is_local_file_list(data):
            kind = "file"
        self._feed.writing(version, payload.mime, len(data), kind=kind)

    def arrived(self, frame: bytes, *, written: bool = True) -> None:
        version = self._version(frame)
        if version is not None:
            self._feed.arrived(version, written=written)

    def failed(self, frame: bytes, reason: str, *, create: bool = True) -> None:
        version = self._version(frame)
        if version is not None:
            self._feed.failed(version, reason, create=create)


class ClipboardDaemon:
    """Daemon running a :class:`SyncEngine` over a clipboard backend and transport."""

    def __init__(
        self,
        config: DaemonConfig,
        *,
        clipboard: ClipboardBackend,
        transport: Transport,
        codec: Codec | None = None,
        backoff: BackoffPolicy | None = None,
        clock: Callable[[], float] = time.monotonic,
        rules: Rules | None = None,
        notices: Any = None,
    ) -> None:
        self._config = config
        self._clipboard = clipboard
        self._transport = transport
        self._codec = codec
        if backoff is None:
            self.backoff = BackoffPolicy(
                base=config.reconnect_delay,
                max_delay=30.0,
                jitter=0.5,
            )
        else:
            self.backoff = backoff
        # Clipboard failures back off from the normal poll interval up to 5 s and
        # reset on the first successful poll.  No jitter: the delay only hides a
        # broken clipboard and a deterministic sequence is easier to reason about.
        interval = max(float(config.poll_interval), 1e-3)
        self.clipboard_backoff = BackoffPolicy(
            base=interval,
            max_delay=max(5.0, interval),
            jitter=0.0,
        )
        self._clock = clock
        self._clipboard_failures = 0
        self._clipboard_warned: dict[str, float] = {}
        # B31: the "no hub" warning is logged on a state change, then rate-limited.
        self._down_since_warn: float | None = None
        self._down_repeats = 0
        # Routing rules and pause (a file in the state dir when main() builds them; in
        # memory otherwise) and the feed that "subscribe" streams from.
        self.rules = rules if rules is not None else Rules()
        self.feed = StatusFeed()
        self.rules.add_listener(self.feed.publish)
        self._node = getattr(transport, "node", None)
        if self._node is not None:
            self._node.on_status(self._on_node_status)
        self._last_hub_key: tuple[Any, ...] | None = None
        # Clips on their way here, for placeholders (docs/design/incoming-status-feed.md).
        self.incoming = IncomingFeed(self.feed.publish, sender_info=self._sender_info)
        on_incoming = getattr(transport, "on_incoming", None)
        if on_incoming is not None:
            on_incoming(self._on_incoming)
        self._engine = SyncEngine(
            device_id=config.device_id,
            clipboard=clipboard,
            transport=transport,
            codec=codec,
            repeat_suppression=config.repeat_suppression,
            ignore_next_window=config.ignore_next_window,
            memory_size=config.memory_size,
            rules=self.rules,
            known_ids=self._known_ids,
            notices=notices,
            display_name=config.name or config.device_id,
            incoming=_IncomingReports(self.incoming),
        )
        # 2026-12-18: an announced image starts the 'Syncing image...' timer, unless
        # this device would drop it anyway (paused, or receiving from it is off).
        on_announce = getattr(transport, "on_announce", None)
        if notices is not None and on_announce is not None:
            def _announced(info: Any, sender_id: str | None) -> None:
                if self.rules.paused:
                    return
                if sender_id is not None and not self.rules.receive_allowed(sender_id):
                    return
                notices.incoming(info)

            on_announce(_announced)
        # The engine is used by the poll loop and by control-socket requests.
        self._engine_lock = threading.Lock()

    def connect(self) -> None:
        """Connect the underlying transport to the relay."""
        self._transport.connect()

    def connect_resilient(
        self,
        *,
        stop_event: threading.Event | None = None,
        sleep: Callable[[float], None] = time.sleep,
        max_attempts: int | None = None,
    ) -> bool:
        """Connect transport with capped exponential backoff and jitter.

        Returns True on success, False if stopped or max_attempts reached.
        Never raises TransportError.
        """
        if isinstance(max_attempts, bool):
            raise ValueError("max_attempts must be an integer, not a bool")
        if max_attempts is not None:
            if not isinstance(max_attempts, int) or max_attempts < 0:
                raise ValueError(
                    f"max_attempts must be a non-negative integer or None, got {max_attempts!r}"
                )
            if max_attempts == 0:
                return False

        attempts = 0
        while True:
            if stop_event is not None and stop_event.is_set():
                return False

            try:
                self._transport.connect()
                return True
            except TransportError as exc:
                logger.warning("Relay connection failed: %s", exc)
                attempts += 1
                if max_attempts is not None and attempts >= max_attempts:
                    return False
                delay = self.backoff.delay(attempts - 1)
                if wait_or_stop(stop_event, delay, sleep=sleep):
                    return False

    def poll_once(self) -> SyncStats:
        """Execute a single sync iteration and return stats."""
        self._tick_status()
        self.incoming.tick()
        with self._engine_lock:
            return self._engine.poll_once()

    _SEND_REPLIES = {
        "sent": (EXIT_OK, "sent"),
        "empty": (EXIT_NOTHING_TO_SEND, "nothing to send (no text or image on the clipboard)"),
        "read_error": (EXIT_OTHER, "could not read the clipboard"),
        "too_large": (EXIT_OTHER, "the clipboard item is too large to send"),
        "queued": (EXIT_OTHER, "not connected; it will be sent after reconnecting"),
        "paused": (EXIT_OTHER, "paused: nothing is sent (clipsync pause off)"),
    }

    # -- status feed -------------------------------------------------------------

    def _known_ids(self) -> list[str]:
        """Every device this one knows of: the remembered roster and the live one."""
        node = self._node
        if node is None:
            return []
        ids: list[str] = []
        known = node.known_devices
        if known is not None:
            ids.extend(d.id for d in known.entries())
        try:
            ids.extend(h.device_id for h in node.roster())
        except Exception:  # noqa: BLE001 - a roster problem must not stop a send
            pass
        return list(dict.fromkeys(ids))

    def status_snapshot(self) -> dict[str, Any]:
        """The ``status`` reply and the first line of ``subscribe``."""
        node = self._node
        view = node.status_snapshot() if node is not None else {"hub": None, "devices": []}
        cfg = self._config
        you_kind = cfg.kind
        if you_kind is None:
            from meshcore.status import infer_kind

            you_kind = infer_kind(cfg.device_id, cfg.name or "")
        return {
            "event": "snapshot",
            "v": 1,
            "time": now_ms(),
            "you": {"id": cfg.device_id, "name": cfg.name or cfg.device_id, "kind": you_kind},
            "connected": bool(self._transport.connected),
            "paused": self.rules.paused,
            "hub": view["hub"],
            "devices": decorate_devices(view["devices"], self.rules, cfg.device_id),
            "rules": self.rules.snapshot(),
            "features": {"incoming": INCOMING_FEED_VERSION},
            "session": self.incoming.session,
            "incoming": self.incoming.snapshot(),
        }

    def _sender_info(self, device_id: str) -> dict[str, Any]:
        """Name, kind and colour of a device, from the remembered roster."""
        node = self._node
        known = node.known_devices if node is not None else None
        device = known.get(device_id) if known is not None else None
        if device is None:
            return {}
        return {"name": device.name, "kind": device.kind, "color": device.color}

    def _on_incoming(self, event: dict[str, Any]) -> None:
        """The early signal from the mesh. Dropped here, like the clip itself, while paused,
        for a sender whose receiving is off, and for this device's own clips (rule 5)."""
        version = event.get("version")
        author = getattr(version, "author", None)
        if author is None or author == self._config.device_id:
            return
        if self.rules.paused or not self.rules.receive_allowed(author):
            return
        if event.get("event") == "coming":
            self.incoming.coming(version, event.get("wire_bytes"), event.get("mime"), event.get("phase"))
        elif event.get("event") == "dropped":
            self.incoming.failed(version, str(event.get("reason")), create=False)

    def open_subscription(self):
        """A ``subscribe`` stream: the snapshot first, then events as they happen."""
        return self.feed.open(self.status_snapshot)

    def _on_node_status(self, event: dict[str, Any]) -> None:
        if event.get("event") == "roster":
            event = dict(event)
            event["devices"] = decorate_devices(
                event.get("devices", []), self.rules, self._config.device_id
            )
        self.feed.publish(event)

    def _tick_status(self) -> None:
        """Publish a ``hub`` event when the hub, its role or our connection changed."""
        node = self._node
        if node is None:
            return
        hub = node.hub_info()
        connected = bool(self._transport.connected)
        key = (connected, hub["id"] if hub else None, hub["role"] if hub else None)
        if key != self._last_hub_key:
            first = self._last_hub_key is None
            self._last_hub_key = key
            if not first:
                self.feed.publish(
                    {"event": "hub", "v": 1, "time": now_ms(), "connected": connected, "hub": hub}
                )

    # -- control socket ----------------------------------------------------------

    def handle_control(self, line: str) -> tuple[int, str]:
        """Run one control-socket request line; returns ``(exit code, message)``."""
        words = line.split()
        command = words[0] if words else ""
        args = words[1:]
        if command in ("ignore-next", "send"):
            return self._control_clipboard(command)
        if command == "status":
            return EXIT_OK, json.dumps(self.status_snapshot(), separators=(",", ":"))
        if command == "rules":
            return self._control_rules(args)
        if command == "pause":
            return self._control_pause(args)
        if command == "pair":
            return self._control_pair(args)
        if command == "group":
            return self._control_group(args)
        return EXIT_OTHER, "unknown command"

    def _control_group(self, args: list[str]) -> tuple[int, str]:
        """``group list`` and ``group revoke ID`` (docs/design/easy-setup.md)."""
        node = getattr(self._transport, "node", None)
        if node is None or not hasattr(node, "list_devices"):
            return EXIT_OTHER, "a device list needs a meshcore config (peers or a relay)"
        if node.removed:
            return EXIT_OTHER, "this device was removed from the group: clipsync join --again"
        if args == ["list"]:
            return EXIT_OK, json.dumps(node.list_devices(), separators=(",", ":"))
        if len(args) == 2 and args[0] == "revoke":
            from meshcore.pairing import PairingError

            try:
                return EXIT_OK, json.dumps({"id": args[1], "cut_off": node.revoke(args[1])},
                                           separators=(",", ":"))
            except PairingError as exc:
                return EXIT_OTHER, str(exc)
        return EXIT_OTHER, "usage: group list | group revoke ID"

    def _control_pair(self, args: list[str]) -> tuple[int, str]:
        """``pair list`` and ``pair approve ROOM CODE`` (docs/design/easy-setup.md).

        The code is never logged: neither here nor by the control server.
        """
        node = getattr(self._transport, "node", None)
        if node is None or not hasattr(node, "approve_join"):
            return EXIT_OTHER, "joining needs a meshcore config (peers or a relay)"
        if args == ["list"]:
            items = []
            for request in node.pair_requests():
                try:
                    record = json.loads(request["info"])
                except (KeyError, TypeError, ValueError):
                    continue
                if not isinstance(record, dict):
                    continue
                items.append({
                    "room": request["room"],
                    "id": str(record.get("id", ""))[:64],
                    "name": str(record.get("name", ""))[:40],
                    "kind": str(record.get("kind", ""))[:16],
                    "role": str(record.get("role", ""))[:16],
                    "via": request.get("via"),
                })
            return EXIT_OK, json.dumps(items, separators=(",", ":"))
        if len(args) == 3 and args[0] == "approve":
            from meshcore.pairing import PairingError

            try:
                record = node.approve_join(args[1], args[2])
            except PairingError as exc:
                return EXIT_OTHER, str(exc)
            return EXIT_OK, json.dumps(
                {"id": record["id"], "name": record["name"], "kind": record["kind"],
                 "role": record["role"]},
                separators=(",", ":"),
            )
        return EXIT_OTHER, "usage: pair list | pair approve ROOM CODE"

    def _control_clipboard(self, command: str) -> tuple[int, str]:
        with self._engine_lock:
            connected = self._transport.connected
            if command == "ignore-next":
                self._engine.arm_ignore_next(flush=connected)
                if self._config.repeat_suppression == "off":
                    return EXIT_OK, 'ignored: repeat_suppression is "off"'
                logger.info("ignore-next armed")
                return EXIT_OK, "armed"
            result = self._engine.send_now()
            logger.info("send requested: %s", result)
            # The state channel accepts a value while offline and syncs it later.
            if result == "sent" and not self._transport.connected:
                result = "queued"
            return self._SEND_REPLIES[result]

    def _control_rules(self, args: list[str]) -> tuple[int, str]:
        if args == ["get"]:
            return EXIT_OK, json.dumps(self.rules.snapshot(), separators=(",", ":"))
        if len(args) == 4 and args[0] == "set" and args[3] in ("on", "off"):
            direction = {"send_to": "send", "receive_from": "receive"}.get(args[1], args[1])
            if direction not in DIRECTIONS:
                return EXIT_OTHER, "usage: rules set send|receive DEVICE-ID on|off"
            try:
                changed = self.rules.set_rule(direction, args[2], args[3] == "on")
            except RulesError as exc:
                return EXIT_OTHER, str(exc)
            logger.info("rule %s %s: %s", direction, args[3], "changed" if changed else "unchanged")
            return EXIT_OK, "changed" if changed else "unchanged"
        return EXIT_OTHER, "usage: rules get | rules set send|receive DEVICE-ID on|off"

    def _control_pause(self, args: list[str]) -> tuple[int, str]:
        if args == ["status"]:
            return EXIT_OK, "paused" if self.rules.paused else "running"
        if args in (["on"], ["off"]):
            pausing = args == ["on"]
            changed = self.rules.set_paused(pausing)
            if changed and pausing:
                with self._engine_lock:
                    dropped = self._engine.clear_outbox()
                if self._node is not None:
                    self._node.cancel_delivery()
                logger.info(
                    "paused: nothing is sent, incoming is ignored (%d queued clip(s) dropped)", dropped
                )
            elif changed:
                logger.info("resumed")
            return EXIT_OK, "paused" if pausing else "running"
        return EXIT_OTHER, "usage: pause on|off|status"

    def run(
        self,
        *,
        stop_event: threading.Event | None = None,
        max_iterations: int | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> int:
        """Run the daemon loop until stopped or maximum iterations reached.

        Parameters
        ----------
        stop_event:
            Optional threading.Event to request clean shutdown.
        max_iterations:
            Optional non-negative int maximum iterations to execute.
        sleep:
            Callable invoked between iterations with sleep duration.

        Returns
        -------
        int:
            Number of iterations executed.
        """
        if isinstance(max_iterations, bool):
            raise ValueError("max_iterations must be an integer, not a bool")
        if max_iterations is not None:
            if not isinstance(max_iterations, int) or max_iterations < 0:
                raise ValueError(
                    f"max_iterations must be a non-negative integer or None, got {max_iterations!r}"
                )
            if max_iterations == 0:
                return 0

        count = 0
        consecutive_failures = 0

        while True:
            if stop_event is not None and stop_event.is_set():
                break
            if max_iterations is not None and count >= max_iterations:
                break

            if not self._transport.connected:
                try:
                    self._transport.connect()
                except TransportError as exc:
                    logger.warning("Transport connect failed: %s", exc)
                    delay = self.backoff.delay(consecutive_failures)
                    consecutive_failures += 1
                    count += 1
                    if wait_or_stop(stop_event, delay, sleep=sleep):
                        break
                    continue
                else:
                    consecutive_failures = 0

            try:
                stats = self.poll_once()
            except CLIPBOARD_FAILURES as exc:
                # Belt and braces: the backends already convert every OS-level
                # failure into ClipboardError and the engine counts those instead of
                # raising, but a clipboard failure must never kill the loop.
                delay = self._note_clipboard_failure(f"{type(exc).__name__}: {exc}")
                count += 1
                if wait_or_stop(stop_event, delay, sleep=sleep):
                    break
                continue
            except TransportError as exc:
                logger.warning("Transport error during poll: %s", exc)
                delay = self.backoff.delay(consecutive_failures)
                consecutive_failures += 1
                count += 1
                if wait_or_stop(stop_event, delay, sleep=sleep):
                    break
                continue

            if stats.clipboard_errors:
                message = self._engine.last_clipboard_error or "clipboard backend failed"
                delay = self._note_clipboard_failure(message)
                count += 1
                if wait_or_stop(stop_event, delay, sleep=sleep):
                    break
                continue

            self._clipboard_failures = 0

            if not self._transport.connected:
                self._note_disconnected()
                delay = self.backoff.delay(consecutive_failures)
                consecutive_failures += 1
                count += 1
                if wait_or_stop(stop_event, delay, sleep=sleep):
                    break
                continue

            consecutive_failures = 0
            self._note_connected()
            count += 1

            if stop_event is not None and stop_event.is_set():
                break
            if max_iterations is not None and count >= max_iterations:
                break

            if wait_or_stop(stop_event, self._config.poll_interval, sleep=sleep):
                break

        return count

    _CLIPBOARD_WARN_INTERVAL = 60.0
    _DISCONNECT_WARN_INTERVAL = 30.0

    def _note_disconnected(self) -> None:
        """Log "no hub" once when it starts, then at most once per 30 s with a count (B31).

        The poll loop runs about five times a second while a member has no hub, so a
        line per pass flooded the journal.
        """
        now = self._clock()
        if self._down_since_warn is None:
            logger.warning("Transport disconnected after poll")
            self._down_since_warn = now
            self._down_repeats = 0
            return
        self._down_repeats += 1
        if now - self._down_since_warn >= self._DISCONNECT_WARN_INTERVAL:
            logger.warning(
                "Transport still disconnected (%d more polls without a hub in the last %.0f s)",
                self._down_repeats,
                now - self._down_since_warn,
            )
            self._down_since_warn = now
            self._down_repeats = 0

    def _note_connected(self) -> None:
        if self._down_since_warn is not None:
            logger.info("Transport connected again")
            self._down_since_warn = None
            self._down_repeats = 0

    def _note_clipboard_failure(self, message: str) -> float:
        """Count a clipboard failure, log it rate-limited, return the retry delay.

        A WARNING is emitted at most once per 60 s per distinct error message, so a
        wedged clipboard does not flood the journal while it stays broken.
        """
        self._clipboard_failures += 1
        now = self._clock()
        last = self._clipboard_warned.get(message)
        if last is None or now - last >= self._CLIPBOARD_WARN_INTERVAL:
            logger.warning(
                "Clipboard backend error (retrying, %d consecutive failure(s)): %s",
                self._clipboard_failures,
                message,
            )
            self._clipboard_warned[message] = now
            while len(self._clipboard_warned) > 32:
                self._clipboard_warned.pop(next(iter(self._clipboard_warned)))
        return self.clipboard_backoff.delay(self._clipboard_failures - 1)

    def close(self) -> None:
        """Idempotently close the underlying transport."""
        self._transport.close()


SETUP_COMMANDS = ("join", "approve", "setup", "doctor", "devices", "revoke")


def _join_notifier() -> Callable[[list[dict[str, Any]]], None]:
    """A desktop notice when a new device waits to join (names only, never a code)."""
    seen: set[str] = set()
    notifier: list[Any] = []

    def changed(requests: list[dict[str, Any]]) -> None:
        for request in requests:
            room = request.get("room")
            if not isinstance(room, str) or room in seen:
                continue
            seen.add(room)
            try:
                record = json.loads(request.get("info", ""))
                name = "".join(c for c in str(record.get("name", "")) if c.isprintable())[:40]
            except (TypeError, ValueError, AttributeError):
                continue
            logger.info("a device waits to join: %s", name or "unnamed")
            try:
                if not notifier:
                    from .notices import DesktopNotifier

                    notifier.append(DesktopNotifier())
                notifier[0].show(
                    f"{name or 'A device'} wants to join clipsync",
                    "Run 'clipsync approve' and type the code shown on that device.",
                )
            except Exception:  # noqa: BLE001 - a notice must never break sync
                pass

    return changed


def _start_control(daemon: ClipboardDaemon) -> ControlServer | None:
    """Open the control socket; without one the daemon still syncs."""
    path = socket_path()
    if path is None:
        logger.warning(
            "no control socket (XDG_RUNTIME_DIR is not set): "
            "'clipsync ignore-next', 'send', 'status', 'rules' and 'pause' will not work"
        )
        return None
    server = ControlServer(path, daemon.handle_control, daemon.open_subscription)
    try:
        server.start()
    except OSError as exc:
        logger.warning("no control socket: %s", exc)
        return None
    return server


def build_codec(config: DaemonConfig) -> Codec | None:
    """Build a FernetCodec from config if an e2e_key is specified, else None."""
    if config.e2e_key is None:
        return None
    return FernetCodec(config.e2e_key)


def build_clipboard(config: DaemonConfig) -> ClipboardBackend:
    """Build the configured clipboard backend.

    ``wayland`` (the default, wl-clipboard), ``xclip`` (opt-in XWayland backend),
    ``file`` (headless/test only) or ``auto`` (resolves via
    :func:`resolve_clipboard_backend`).  This constructs the object; for non-auto
    backends it never runs a clipboard program and never probes the environment (see
    :func:`check_clipboard_backend` for the startup check).
    """
    backend = config.clipboard_backend
    if backend == "auto":
        backend, _ = resolve_clipboard_backend()
    if backend == "file":
        if config.clipboard_file is None:
            raise ValueError("clipboard_backend='file' requires clipboard_file")
        return FileClipboardBackend(config.clipboard_file)
    # A mesh state value holds less than the wire protocol allows: bigger images
    # are shrunk on read.
    limit = MESH_IMAGE_BYTES if config.uses_meshcore() else LEGACY_IMAGE_BYTES
    if backend == "xclip":
        return XclipClipboardBackend(
            max_image_bytes=limit,
            image_paste_format=config.image_paste_format,
            image_helper=config.image_helper,
            png_copy_max_pixels=int(config.png_copy_max_megapixels * 1_000_000),
        )
    return WlClipboardBackend(max_image_bytes=limit)


def check_clipboard_backend(
    config: DaemonConfig,
    *,
    env: Mapping[str, str] | None = None,
    which: Callable[[str], str | None] | None = None,
) -> tuple[str, str | None]:
    """Raise :class:`ConfigError` if the configured backend cannot work here.

    For explicit backends ('wayland', 'xclip', 'file'), checks that the required
    binary/display is available and returns (backend_name, None).
    For auto backends (absent in config or explicitly 'auto'), runs auto-resolution
    and returns (resolved_backend_name, reason).
    """
    if not config.clipboard_backend_explicit or config.clipboard_backend == "auto":
        backend, reason = resolve_clipboard_backend(env=env, which=which)
        return backend, reason

    problem = backend_unavailable_reason(config.clipboard_backend, env=env, which=which)
    if problem is not None:
        raise ConfigError(
            f"clipboard_backend = {config.clipboard_backend!r}: {problem}"
        )
    return config.clipboard_backend, None


def build_transport(config: DaemonConfig) -> Transport:
    """Build the default RelayTransport client."""
    return RelayTransport(
        config.relay_url,
        config.token,
        reconnect_delay=config.reconnect_delay,
        connect_timeout=config.connect_timeout,
    )


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    import clipsync

    parser = argparse.ArgumentParser(
        prog="clipsync",
        description="Two-way clipboard synchronization daemon.",
        epilog="Commands for a running daemon: 'clipsync ignore-next', 'send', 'status', "
        "'subscribe', 'rules' and 'pause' (each takes --help).",
    )
    parser.add_argument(
        "--config",
        type=str,
        default="~/.config/clipsync/config.toml",
        help="Path to TOML configuration file (default: ~/.config/clipsync/config.toml)",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Poll once, print stats JSON to stdout, and exit.",
    )
    parser.add_argument(
        "--log-level",
        type=str.upper,
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        default="INFO",
        help="Logging level (default: INFO)",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {clipsync.__version__}",
    )
    return parser.parse_args(argv)


def _install_stop_handlers() -> threading.Event:
    """Return an event that SIGINT/SIGTERM set, including a SIGTERM seen early."""
    stop = threading.Event()

    def _sig_handler(_signum: int, _frame: Any) -> None:
        stop.set()

    try:
        signal.signal(signal.SIGINT, _sig_handler)
        signal.signal(signal.SIGTERM, _sig_handler)
    except (ValueError, AttributeError):
        pass
    # Checked after installing, so a signal cannot fall between the two.
    if _early_stop.is_set():
        stop.set()
    return stop


def _run_relay(
    config: DaemonConfig,
    *,
    once: bool,
    stop_event: threading.Event | None,
) -> int:
    """Run a relay-only daemon (serves its groups, no clipboard, no codec)."""
    # Before start(): a stop request during startup must still shut down cleanly.
    run_stop = stop_event
    if run_stop is None and not once:
        run_stop = _install_stop_handlers()

    from meshcore.node import Node

    node = Node(config.to_mesh_config())
    try:
        node.start()
    except PortInUseError as exc:
        sys.stderr.write(f"Relay startup error: {exc}\n")
        return EXIT_PORT_IN_USE
    except Exception as exc:  # noqa: BLE001 - report a startup failure to the CLI
        sys.stderr.write(f"Relay startup error: {exc}\n")
        return 1

    logger.info(
        "relay serving groups %s on %s:%s",
        ", ".join(group.id for group in config.serve_groups),
        config.bind,
        config.port,
    )
    if once or run_stop is None:
        node.stop()
        return 0

    try:
        while not run_stop.wait(0.2):
            pass
    except KeyboardInterrupt:
        pass
    finally:
        node.stop()
    return 0


def main(
    argv: Sequence[str] | None = None,
    *,
    clipboard_factory: Callable[[DaemonConfig], ClipboardBackend] | None = None,
    transport_factory: Callable[[DaemonConfig], Transport] | None = None,
    codec_factory: Callable[[DaemonConfig], Codec | None] | None = None,
    stop_event: threading.Event | None = None,
) -> int:
    """CLI entry point for the clipsync daemon (and ``ignore-next`` / ``send``).

    Returns exit code: 0 success, 1 transport or startup error, 2 config/CLI error,
    3 (``EXIT_PORT_IN_USE``) a listen port is already taken.
    """
    words = list(sys.argv[1:] if argv is None else argv)
    if words and words[0] in COMMANDS:
        return run_cli(words)
    if words and words[0] == "incoming":  # the feed's test client (clipsync.incoming_reader)
        from .incoming_reader import main as incoming_main

        return incoming_main(words[1:])
    if words and words[0] in SETUP_COMMANDS:
        from .setup import run_setup

        return run_setup(words)
    try:
        args = _parse_args(argv)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2

    resolved_backend: str | None = None
    resolved_reason: str | None = None
    try:
        config_path = Path(args.config).expanduser()
        config = load_config(config_path)
        ensure_no_placeholders(config)
        if clipboard_factory is None and config.role != "relay":
            resolved_backend, resolved_reason = check_clipboard_backend(config)
            if resolved_backend != config.clipboard_backend:
                config = dataclasses.replace(config, clipboard_backend=resolved_backend)
    except ConfigError as exc:
        sys.stderr.write(f"Configuration error: {exc}\n")
        return 2

    # Configure logging only for a run that passed validation.  Config-error paths
    # (and tests that exercise them) must not reconfigure global logging, which
    # would detach pytest/ROS capture handlers for later tests in the same process.
    logging.basicConfig(
        level=getattr(logging, args.log_level, logging.INFO),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        stream=sys.stderr,
        force=True,
    )

    # --once keeps the default SIGTERM action: it has no loop to ask to stop.
    if args.once and signal.getsignal(signal.SIGTERM) is _note_early_stop:
        signal.signal(signal.SIGTERM, signal.SIG_DFL)
        if _early_stop.is_set():
            return 0
    # Installed before anything is built, so startup can be interrupted cleanly.
    if stop_event is None and not args.once:
        stop_event = _install_stop_handlers()

    if resolved_reason is not None:
        logger.info("clipboard backend: %s (auto: %s)", resolved_backend, resolved_reason)
    elif resolved_backend is not None:
        logger.info("clipboard backend: %s", resolved_backend)

    if config.role == "relay":
        return _run_relay(config, once=args.once, stop_event=stop_event)

    mesh_mode = config.uses_meshcore()
    make_clipboard = clipboard_factory or build_clipboard
    if transport_factory is not None:
        make_transport = transport_factory
    elif mesh_mode:
        from meshcore.node import Node
        from .state_transport import MeshStateTransport

        def _make_mesh_transport(cfg: DaemonConfig) -> Transport:
            node = Node(cfg.to_mesh_config())
            # Hear about devices that wait to join, and tell the user (2026-12-24).
            node.enable_pairing()
            node.on_pair_waiting(_join_notifier())
            return MeshStateTransport(node)

        make_transport = _make_mesh_transport
    else:
        make_transport = build_transport
    clipboard = make_clipboard(config)
    transport = make_transport(config)
    # On meshcore, meshcore owns payload encryption; clipsync's codec is only for
    # the legacy single-relay path. An explicitly injected factory still wins.
    if codec_factory is not None:
        codec = codec_factory(config)
    elif mesh_mode:
        codec = None
    else:
        codec = build_codec(config)

    # The routing rules and the pause switch live beside the other state, not in config.toml.
    state_dir = Path(config.state_dir).expanduser() if config.state_dir else default_state_dir()
    notices = None
    if mesh_mode and config.notify_images and transport_factory is None:
        from .notices import DesktopNotifier, ImageNotices

        notices = ImageNotices(DesktopNotifier(), config.device_id)
    daemon = ClipboardDaemon(
        config,
        clipboard=clipboard,
        transport=transport,
        codec=codec,
        rules=Rules(state_dir / RULES_FILE),
        notices=notices,
    )
    if getattr(daemon, "rules", None) is not None and daemon.rules.paused:
        logger.warning("clipsync is paused (clipsync pause off to resume)")

    if args.once:
        try:
            daemon.connect()
        except TransportError as exc:
            sys.stderr.write(f"Transport connection error: {exc}\n")
            daemon.close()
            return 1
        except PortInUseError as exc:
            sys.stderr.write(f"clipsync: {exc}\n")
            daemon.close()
            return EXIT_PORT_IN_USE

        try:
            stats = daemon.poll_once()
            stats_json = json.dumps(dataclasses.asdict(stats), separators=(",", ":"))
            sys.stdout.write(stats_json + "\n")
            sys.stdout.flush()
        except CLIPBOARD_FAILURES as exc:
            # A single bad read must not turn --once into a traceback; the exit code
            # for a successful run stays 0 and the failure is reported on stderr.
            sys.stderr.write(f"Clipboard error: {exc}\n")
            return 0
        finally:
            daemon.close()
        return 0

    control: ControlServer | None = None
    try:
        control = _start_control(daemon)
        daemon.run(stop_event=stop_event)
    except KeyboardInterrupt:
        pass
    except PortInUseError as exc:
        sys.stderr.write(f"clipsync: {exc}\n")
        return EXIT_PORT_IN_USE
    finally:
        if control is not None:
            control.close()
        daemon.close()

    return 0


if __name__ == "__main__":
    sys.exit(main())
