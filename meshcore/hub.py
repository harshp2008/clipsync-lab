"""Generic WebSocket hub server for meshcore."""

from __future__ import annotations

import asyncio
import contextlib
import errno
import hmac
from http import HTTPStatus
import json
import logging
import socket
import threading
import time
from typing import Any, Callable, Iterable

import websockets

from meshcore.addressing import PortInUseError
from meshcore.delivery import (
    encode_ack_ready,
    encode_item_ack,
    encode_item_held,
    item_id,
    parse_item_id,
)
from meshcore.config import DEFAULT_MAX_FRAME_BYTES, GroupConfig
from meshcore.link import ws_auth_header, ws_is_closed, ws_serve
from meshcore.coordination import (
    MAX_CLOCK_AHEAD_S,
    MAX_STATE_KEYS_PER_GROUP,
    StateRegister,
    StateVersion,
    order,
)
from meshcore.messages import (
    ACK_VERSION,
    ACK_TYPES,
    CONTROL_ACK_SUB,
    CONTROL_HELLO,
    CONTROL_LEAVING,
    CONTROL_STATE_SYNC,
    CONTROL_STATUS_SUB,
    Hello,
    STATE_MAGIC,
    StateFrame,
    decode_hello,
    decode_state_frame_ex,
    encode_roster,
    wrap_data_envelope,
)
from meshcore.status import (
    MAX_KNOWN_DEVICES,
    ROLE_RELAY,
    KnownDevices,
    encode_status_flow,
    encode_status_roster,
)

RELAY_MAX_FRAME_BYTES: int = DEFAULT_MAX_FRAME_BYTES
logger = logging.getLogger("meshcore.hub")

# Upper bound on each wait in the shutdown sequence (B14). A healthy stop takes a
# few milliseconds; these only matter for a peer that never answers the close.
_SHUTDOWN_STEP_TIMEOUT_S = 1.0

# A device that left without a close (Wi-Fi range, power) is given up after about this
# long; until then it counts as online and its clips pile up in memory (B64). The devices
# ping every 20 or 30 s, so the hub only ever asks a phone that is asleep, and rarely,
# because every question wakes it. The kernel does this, so a pong that waits behind a
# large frame is no problem.
DEAD_PEER_TIMEOUT_S = 420
DEAD_PEER_IDLE_S = 300  # nothing received for this long: start asking
DEAD_PEER_PROBE_S = 30  # and ask again this often

# Clips per group whose confirmations are remembered (memory only).
_MAX_DELIVERIES = 32
# Event channel outbox (plan Part 1a): per offline device at most this many events, and
# per group at most this many bytes in all; the oldest go first. Memory only.
MAX_OUTBOX_EVENTS = 64
MAX_OUTBOX_BYTES = 16 * 1024 * 1024
# Event IDs per group remembered, so a resent event is not forwarded twice.
_MAX_EVENTS_SEEN = 1024

__all__ = [
    "DEFAULT_MAX_FRAME_BYTES",
    "HubServer",
    "RELAY_MAX_FRAME_BYTES",
]


def _cancel_pending_tasks(loop: asyncio.AbstractEventLoop) -> None:
    """Cancel and drain tasks left on a loop that is about to close.

    websockets can leave a ``close_connection`` task pending when the peer
    disappears while the server is shutting down; closing the loop then makes
    asyncio log "Task was destroyed but it is pending".  Drain them here so a
    stop() is quiet.
    """
    if loop.is_closed():
        return
    pending = [task for task in asyncio.all_tasks(loop) if not task.done()]
    if not pending:
        return
    for task in pending:
        task.cancel()
    with contextlib.suppress(Exception):
        loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))


def _server_connections(server: Any) -> list[Any]:
    """Every connection the websockets server tracks, handshakes and closing included.

    10.4 (legacy API) keeps them in ``server.websockets``; 13+ in ``server.handlers``.
    13+'s ``server.connections`` lists open ones only, which is not enough to abort a
    peer that never answers the close (B10).
    """
    conns = getattr(server, "handlers", None)
    if conns is None:
        conns = getattr(server, "websockets", None)
    return list(conns or ())


def _watch_dead_peer(ws: Any) -> None:
    """Let the kernel end the connection when the peer's machine stops answering."""
    transport = getattr(ws, "transport", None)
    sock = transport.get_extra_info("socket") if transport is not None else None
    if sock is None:
        return
    tcp = socket.IPPROTO_TCP
    options = [
        (socket.SOL_SOCKET, "SO_KEEPALIVE", 1),
        (tcp, "TCP_KEEPIDLE", DEAD_PEER_IDLE_S),
        (tcp, "TCP_KEEPINTVL", DEAD_PEER_PROBE_S),
        (tcp, "TCP_KEEPCNT", max(1, (DEAD_PEER_TIMEOUT_S - DEAD_PEER_IDLE_S) // DEAD_PEER_PROBE_S)),
        # The keepalive above only runs while nothing is waiting to be sent.
        (tcp, "TCP_USER_TIMEOUT", DEAD_PEER_TIMEOUT_S * 1000),
    ]
    for level, name, value in options:
        option = getattr(socket, name, None)  # not every system has them all
        if option is not None:
            with contextlib.suppress(OSError):
                sock.setsockopt(level, option, value)


def _ws_state_name(ws: Any) -> str:
    state = getattr(ws, "state", None)
    if state is None:
        protocol = getattr(ws, "protocol", None)
        state = getattr(protocol, "state", None)
    return getattr(state, "name", "")


class HubServer:
    """Synchronous lifecycle wrapper around an asyncio WebSocket hub server."""

    def __init__(
        self,
        *,
        token: str | None = None,
        host: str = "127.0.0.1",
        port: int = 0,
        max_frame_bytes: int = DEFAULT_MAX_FRAME_BYTES,
        device_id: str | None = None,
        name: str | None = None,
        perm: int | None = None,
        temp_rank: int | None = None,
        will_hub: bool = True,
        on_data: Callable[[str | None, bytes], None] | None = None,
        group_id: str = "default",
        groups: Iterable[GroupConfig] | None = None,
        state_registers: dict[str, StateRegister] | None = None,
        wall_clock: Callable[[], float] | None = None,
        on_state_stat: Callable[[str, int], None] | None = None,
        on_state_won: Callable[[str, StateVersion, bytes, bytes], None] | None = None,
        kind: str | None = None,
        known_by_group: dict[str, KnownDevices] | None = None,
        hub_role: str = ROLE_RELAY,
        status_id: str | None = None,
        status_name: str | None = None,
        on_status: Callable[[dict[str, Any]], None] | None = None,
        local_acks: bool = False,
        on_delivery: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        if not isinstance(host, str) or len(host) == 0:
            raise ValueError("host must be a non-empty string")
        if isinstance(port, bool) or not isinstance(port, int) or port < 0 or port > 65535:
            raise ValueError(f"port must be an int between 0 and 65535, got {port!r}")
        if isinstance(max_frame_bytes, bool) or not isinstance(max_frame_bytes, int) or max_frame_bytes <= 0:
            raise ValueError(
                f"max_frame_bytes must be a positive int, got {max_frame_bytes!r}"
            )

        if groups is None:
            if not isinstance(token, str) or len(token) == 0:
                raise ValueError("token must be a non-empty string when groups is None")
            if not isinstance(group_id, str) or not group_id.strip():
                raise ValueError("group_id must be a non-empty string")
            self._groups: tuple[GroupConfig, ...] = (GroupConfig(group_id.strip(), token),)
        else:
            groups_tuple = tuple(groups)
            if not groups_tuple:
                raise ValueError("groups must not be empty when provided")
            for g in groups_tuple:
                if not isinstance(g, GroupConfig):
                    raise ValueError(f"All groups must be GroupConfig instances, got {type(g).__name__}")
            g_ids = [g.id for g in groups_tuple]
            g_tokens = [g.token for g in groups_tuple]
            if len(set(g_ids)) != len(g_ids):
                raise ValueError("serve_groups ids must be unique")
            if len(set(g_tokens)) != len(g_tokens):
                raise ValueError("serve_groups tokens must be unique")
            self._groups = groups_tuple

        self._token: str | None = token
        self._group_id: str = group_id
        self._host: str = host
        self._port: int = port
        self._max_frame_bytes: int = max_frame_bytes
        self._device_id: str | None = device_id
        self._name: str | None = name
        self._perm: int | None = perm
        self._temp_rank: int | None = temp_rank
        self._will_hub: bool = will_hub
        self._on_data: Callable[[str | None, bytes], None] | None = on_data

        self._bound_port: int = 0
        self._running: bool = False
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._server: Any = None
        self._stop_event: asyncio.Event | None = None
        # Set when shutdown begins; the handler turns away anything that still
        # gets through (B14).
        self._stopping: bool = False
        self._clients: dict[Any, asyncio.Queue[bytes | str]] = {}
        self._hello_by_ws: dict[Any, Hello] = {}
        self._group_by_ws: dict[Any, str] = {}
        self._state_capable_ws: set[Any] = set()
        # Per client, the last state version we put on its wire. Guards the
        # snapshot/forward overlap: a client must not receive the same version
        # twice (S7 counts frames; duplicates would also be wasted traffic).
        self._state_sent_versions: dict[Any, dict[str, StateVersion]] = {}

        if state_registers is not None:
            self._state_registers = dict(state_registers)
        else:
            self._state_registers = {
                g.id: StateRegister(MAX_STATE_KEYS_PER_GROUP) for g in self._groups
            }
        self._wall_clock: Callable[[], float] = (
            wall_clock if wall_clock is not None else time.time
        )
        self._on_state_stat = on_state_stat
        self._on_state_won = on_state_won
        self._last_skew_warn_by_author: dict[str, float] = {}

        # Status feed (docs/design/status-protocol.md). Only members that sent
        # status_sub get status messages; the hub's own device (when it has one) is
        # served through on_status instead of a websocket.
        self._kind: str | None = kind
        self._known: dict[str, KnownDevices] = {g.id: KnownDevices() for g in self._groups}
        if known_by_group is not None:
            self._known.update(known_by_group)
        self._hub_role: str = hub_role
        self._status_id: str | None = status_id if status_id is not None else device_id
        self._status_name: str | None = status_name if status_name is not None else name
        self._on_status = on_status
        self._status_ws: set[Any] = set()

        # Delivery acks (docs/design/delivery-acks.md): the members that opted in, whether
        # the hub's own device confirms, and who confirmed each recent clip.
        self._ack_ws: set[Any] = set()
        # The ack version each opted-in connection agreed (1 = old names, for the app).
        self._ack_version_by_ws: dict[Any, int] = {}
        # Event channel: group -> device -> event ID -> (expires, monotonic; frame).
        self._outbox: dict[str, dict[str, dict[StateVersion, tuple[float, bytes]]]] = {}
        self._events_seen: dict[str, dict[StateVersion, None]] = {}
        self._local_acks: bool = local_acks
        self._on_delivery = on_delivery
        self._deliveries: dict[str, dict[StateVersion, dict[str, Any]]] = {
            g.id: {} for g in self._groups
        }

        self._lock = threading.Lock()
        self._clients_lock = threading.Lock()
        # Close tasks of drop_clients(), held so they are not collected half way.
        self._closing: set[asyncio.Task[None]] = set()
        self._started_event = threading.Event()
        self._start_error: BaseException | None = None

    @property
    def host(self) -> str:
        """Host address."""
        return self._host

    @property
    def port(self) -> int:
        """Actual bound port, or initial port if not yet listening."""
        return self._bound_port if self._bound_port != 0 else self._port

    @property
    def running(self) -> bool:
        """Whether the server is currently running and listening."""
        return self._running

    @property
    def groups(self) -> tuple[GroupConfig, ...]:
        """Tuple of groups served by this HubServer."""
        return self._groups

    def set_on_data(self, callback: Callable[[str | None, bytes], None] | None) -> None:
        """Set or update the callback for receiving client app payloads."""
        self._on_data = callback

    def __enter__(self) -> HubServer:
        self.start()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: Any,
    ) -> None:
        self.stop()

    def start(self) -> None:
        """Start listening in a dedicated background thread.

        Blocks until the socket is listening or raises OSError on bind failure.
        Idempotent.
        """
        with self._lock:
            if self._running:
                return
            self._started_event = threading.Event()
            self._start_error = None
            self._thread = threading.Thread(
                target=self._run_loop, name="meshcore-hub-server", daemon=True
            )
            self._thread.start()

        self._started_event.wait()
        if self._start_error is not None:
            if self._thread is not None and self._thread.is_alive():
                self._thread.join()
            err = self._start_error
            self._thread = None
            self._loop = None
            self._server = None
            self._running = False
            if isinstance(err, OSError):
                raise err
            raise OSError(str(err)) from err

    def observe_self(self) -> None:
        """Record the hub's own device as a known device (it is always online).

        Called when the device becomes the hub, not when its standby server starts: only
        the hub hands out colours, and a member that numbered itself before it had heard
        from the hub could end up with the same colour as another device.
        """
        own = self._known.get(self._group_id) if self._device_id is not None else None
        if own is not None and self._device_id is not None:
            own.observe(self._device_id, self._name or self._device_id, self._kind)
        self._broadcast_status_roster(self._group_id)

    def stop(self, timeout: float = 5.0) -> None:
        """Stop the server, disconnect clients, release port, and join thread.

        Idempotent. Waits at most ``timeout`` seconds for the loop thread to
        exit; a timed-out thread keeps its reference so a later ``stop()`` can
        retry instead of blocking forever.
        """
        with self._lock:
            if not self._running and self._thread is None:
                return
            self._running = False
            loop = self._loop
            thread = self._thread

        if loop is not None and loop.is_running():
            with contextlib.suppress(RuntimeError):
                loop.call_soon_threadsafe(self._signal_stop)

        if thread is not None and thread.is_alive():
            thread.join(timeout=timeout)

        with self._lock:
            if thread is not None and thread.is_alive():
                return
            self._thread = None
            self._loop = None
            self._server = None
            self._stop_event = None
            with self._clients_lock:
                self._clients.clear()
                self._hello_by_ws.clear()
                self._group_by_ws.clear()
                self._state_capable_ws.clear()
                self._state_sent_versions.clear()
                self._status_ws.clear()
                self._ack_ws.clear()
                self._ack_version_by_ws.clear()

    def _signal_stop(self) -> None:
        if self._stop_event is not None and not self._stop_event.is_set():
            self._stop_event.set()

    def roster(self, group_id: str | None = None) -> list[Hello]:
        """Return the current roster for a group sorted by coordination.order."""
        if group_id is None:
            if len(self._groups) == 1:
                return self.roster(self._groups[0].id)
            devices: list[Hello] = []
            if self._device_id is not None:
                devices.append(
                    Hello(
                        device_id=self._device_id,
                        name=self._name if self._name is not None else self._device_id,
                        perm=self._perm,
                        temp_rank=self._temp_rank,
                        will_hub=self._will_hub,
                        kind=self._kind,
                        group_id=self._group_id,
                    )
                )
            with self._clients_lock:
                devices.extend(self._hello_by_ws.values())
            return order(devices)

        devices = []
        if self._device_id is not None and self._group_id == group_id:
            devices.append(
                Hello(
                    device_id=self._device_id,
                    name=self._name if self._name is not None else self._device_id,
                    perm=self._perm,
                    temp_rank=self._temp_rank,
                    will_hub=self._will_hub,
                    kind=self._kind,
                    group_id=self._group_id,
                )
            )
        with self._clients_lock:
            for ws, hello in self._hello_by_ws.items():
                if self._group_by_ws.get(ws) == group_id:
                    devices.append(hello)
        return order(devices)

    # -- status feed -------------------------------------------------------------

    def known_devices(self, group_id: str | None = None) -> KnownDevices:
        """The remembered devices of a group (the only group when ``group_id`` is None)."""
        if group_id is None:
            group_id = self._groups[0].id
        return self._known[group_id]

    def _hub_info(self) -> dict[str, Any] | None:
        if self._status_id is None:
            return None
        return {
            "id": self._status_id,
            "name": self._status_name or self._status_id,
            "role": self._hub_role,
        }

    def online_ids(self, group_id: str) -> set[str]:
        """Ids of the devices of ``group_id`` connected now, the hub's own device included."""
        return self._online_ids(group_id)

    def _online_ids(self, group_id: str) -> set[str]:
        """Ids of the devices connected now, the hub's own device included."""
        with self._clients_lock:
            ids = {
                hello.device_id
                for ws, hello in self._hello_by_ws.items()
                if self._group_by_ws.get(ws) == group_id
            }
        if self._device_id is not None and self._group_id == group_id:
            ids.add(self._device_id)
        return ids

    def status_view(self, group_id: str | None = None) -> dict[str, Any]:
        """Hub and devices as the status feed shows them now (a roster event, no ``you``)."""
        if group_id is None:
            group_id = self._groups[0].id
        return {
            "hub": self._hub_info(),
            "devices": self._known[group_id].view(self._online_ids(group_id)),
        }

    def _notify_local_status(self, event: dict[str, Any]) -> None:
        """Tell the hub's own device (it has no websocket to itself)."""
        if self._on_status is None:
            return
        try:
            self._on_status(event)
        except Exception:
            logger.debug("status callback failed", exc_info=True)

    def _send_status_roster(self, group_id: str, ws: Any, queue: Any) -> None:
        if ws_is_closed(ws):
            return
        hello = self._hello_by_ws.get(ws)
        if hello is None:
            return
        view = self.status_view(group_id)
        queue.put_nowait(
            encode_status_roster(
                you=hello.device_id,
                hub=view["hub"],
                devices=view["devices"],
                now_ms=int(self._wall_clock() * 1000),
            )
        )

    def _broadcast_status_roster(self, group_id: str) -> None:
        """Send the roster to every subscribed member of the group and to the local device."""
        loop = self._loop
        if loop is None or not loop.is_running():
            return
        try:
            current_loop = asyncio.get_running_loop()
        except RuntimeError:
            current_loop = None
        if current_loop is not loop:
            loop.call_soon_threadsafe(self._broadcast_status_roster, group_id)
            return
        with self._clients_lock:
            targets = [
                (ws, self._clients.get(ws))
                for ws in list(self._status_ws)
                if self._group_by_ws.get(ws) == group_id
            ]
        for ws, queue in targets:
            if queue is not None:
                self._send_status_roster(group_id, ws, queue)
        if self._device_id is not None and self._group_id == group_id:
            view = self.status_view(group_id)
            self._notify_local_status(
                {
                    "event": "roster",
                    "v": 1,
                    "time": int(self._wall_clock() * 1000),
                    "you": self._device_id,
                    "hub": view["hub"],
                    "devices": view["devices"],
                }
            )

    def _emit_flow(
        self,
        group_id: str,
        sender_id: str | None,
        sender_ws: Any,
        frame: StateFrame,
        delivered: list[str],
        confirms: set[str],
    ) -> None:
        """Tell the sender where its clip went and each receiver where it came from.

        Only metadata: who, content type, size of the (encrypted) value, time. Each
        device is told about its own flows and nobody else's. Runs on the loop thread.

        A receiver in ``confirms`` gets its ``in`` only when it confirms the clip, so the
        feed does not say "arrived" before it did (:meth:`_handle_ack`).
        """
        if not delivered or sender_id is None:
            return
        now_ms = int(self._wall_clock() * 1000)
        nbytes = len(frame.body)
        with self._clients_lock:
            queue_by_id = {
                hello.device_id: self._clients.get(other_ws)
                for other_ws, hello in self._hello_by_ws.items()
                if self._group_by_ws.get(other_ws) == group_id and other_ws in self._status_ws
            }
        extra: dict[str, Any] = {}
        if self._is_ack_device(group_id, sender_id):
            extra = {
                "item": item_id(frame.version),
                "confirms": [d for d in delivered if d in confirms],
            }
        if sender_id == self._device_id:
            local_extra = dict(extra)
            if "item" in local_extra:
                local_extra["clip"] = local_extra["item"]  # the feed's version 1 name
            self._notify_local_status(
                {"event": "flow", "v": 1, "dir": "out", "to": list(delivered),
                 "mime": frame.mime, "bytes": nbytes, "time": now_ms, **local_extra}
            )
        elif queue_by_id.get(sender_id) is not None:
            queue_by_id[sender_id].put_nowait(
                encode_status_flow(
                    direction="out", peers=list(delivered), mime=frame.mime, nbytes=nbytes,
                    now_ms=now_ms, **extra,
                )
            )
        for target in delivered:
            if target in confirms:
                continue
            if target == self._device_id:
                self._notify_local_status(
                    {"event": "flow", "v": 1, "dir": "in", "from": sender_id,
                     "mime": frame.mime, "bytes": nbytes, "time": now_ms}
                )
            elif queue_by_id.get(target) is not None:
                queue_by_id[target].put_nowait(
                    encode_status_flow(
                        direction="in", peers=sender_id, mime=frame.mime, nbytes=nbytes, now_ms=now_ms
                    )
                )

    # -- event channel -------------------------------------------------------------

    def _route_event(self, group_id: str, sender_ws: Any, frame: StateFrame, payload: bytes) -> int:
        """Deliver an event frame once: now to every addressed device online, later (on its
        ``state_sync``) to every addressed device the group knows that is offline, until its
        ``ttl`` runs out. Never stored as the key's value. Runs on the loop thread."""
        version = frame.version
        seen = self._events_seen.setdefault(group_id, {})
        if version in seen:
            return 0  # sent again (a lost answer, a reconnect): everyone has it or has it queued
        seen[version] = None
        while len(seen) > _MAX_EVENTS_SEEN:
            seen.pop(next(iter(seen)))
        online: set[str] = set()
        delivered: list[str] = []
        with self._clients_lock:
            for other_ws, other_queue in list(self._clients.items()):
                if self._group_by_ws.get(other_ws) != group_id or ws_is_closed(other_ws):
                    continue
                target_id = self._device_id_of(other_ws)
                # Not yet state_sync: it gets the event from the outbox when it says it.
                if target_id is None or other_ws not in self._state_capable_ws:
                    continue
                online.add(target_id)
                if (
                    other_ws == sender_ws
                    or target_id == version.author
                    or not frame.addressed_to(target_id)
                ):
                    continue
                other_queue.put_nowait(payload)
                if target_id not in delivered:
                    delivered.append(target_id)
        if self._device_id is not None and self._group_id == group_id:
            online.add(self._device_id)
            if version.author != self._device_id and frame.addressed_to(self._device_id):
                delivered.append(self._device_id)
                if self._on_state_won is not None:
                    try:  # the hub's own node tells events from states by the header
                        self._on_state_won(frame.key, version, frame.body, payload)
                    except Exception:
                        pass
        known = self._known.get(group_id)
        offline = [
            entry.id
            for entry in (known.entries() if known is not None else [])
            if entry.id not in online and entry.id != version.author and frame.addressed_to(entry.id)
        ]
        if frame.to is not None:  # addressed to a device the hub has never seen: keep it too
            offline += [d for d in frame.to if d not in online and d != version.author and d not in offline]
        if offline:
            expires = time.monotonic() + (frame.ttl or 0)
            group_box = self._outbox.setdefault(group_id, {})
            for device_id in offline:
                box = group_box.setdefault(device_id, {})
                box[version] = (expires, payload)
                while len(box) > MAX_OUTBOX_EVENTS:
                    box.pop(next(iter(box)))
            self._trim_outbox(group_id)
        sender_id = version.author
        if delivered:
            self._emit_flow(group_id, sender_id, sender_ws, frame, delivered, set())
        if self._on_state_stat is not None and delivered:
            self._on_state_stat("sent", len(delivered))
        # Delivered now plus queued for later: 0 means it reached nobody at all.
        return len(delivered) + len(offline)

    def _trim_outbox(self, group_id: str) -> None:
        """Drop expired events, then the oldest, until the group's outbox fits its budget."""
        group_box = self._outbox.get(group_id)
        if not group_box:
            return
        now = time.monotonic()
        for device_id in list(group_box):
            box = group_box[device_id]
            for version in [v for v, (expires, _) in box.items() if expires <= now]:
                del box[version]
            if not box:
                del group_box[device_id]
        total = sum(len(f) for box in group_box.values() for _, f in box.values())
        while total > MAX_OUTBOX_BYTES and group_box:
            oldest = min(
                ((d, v) for d, box in group_box.items() for v in box),
                key=lambda dv: dv[1],
            )
            device_id, version = oldest
            total -= len(group_box[device_id].pop(version)[1])
            if not group_box[device_id]:
                del group_box[device_id]

    def _flush_outbox(self, group_id: str, ws: Any, queue: Any) -> int:
        """A device said ``state_sync``: give it its queued events, oldest first, once."""
        device_id = self._device_id_of(ws)
        if device_id is None:
            return 0
        self._trim_outbox(group_id)
        box = self._outbox.get(group_id, {}).pop(device_id, None)
        if not box:
            return 0
        for _, frame in sorted(box.items(), key=lambda kv: kv[0]):
            queue.put_nowait(frame[1])
        return len(box)

    def outbox_size(self, group_id: str) -> dict[str, int]:
        """Queued events per offline device (for tests and the status page)."""
        self._trim_outbox(group_id)
        return {d: len(box) for d, box in self._outbox.get(group_id, {}).items()}

    def _device_id_of(self, ws: Any) -> str | None:
        hello = self._hello_by_ws.get(ws)
        return hello.device_id if hello is not None else None

    # -- delivery acks -----------------------------------------------------------

    def set_local_acks(self, enabled: bool) -> None:
        """Whether the hub's own device confirms the clips it applies."""
        self._local_acks = enabled

    def _is_ack_device(self, group_id: str, device_id: str) -> bool:
        if device_id == self._device_id and group_id == self._group_id:
            return self._local_acks
        with self._clients_lock:
            return any(
                self._group_by_ws.get(ws) == group_id and self._device_id_of(ws) == device_id
                for ws in self._ack_ws
            )

    def _delivery(self, group_id: str, frame: StateFrame) -> dict[str, Any]:
        """The record of a stored clip: what the feed says about it and who confirmed."""
        records = self._deliveries[group_id]
        record = records.get(frame.version)
        if record is None:
            record = records[frame.version] = {
                "mime": frame.mime, "bytes": len(frame.body), "acked": set(),
                "sent_to": set(), "direct": tuple(frame.direct or ()),
            }
            while len(records) > _MAX_DELIVERIES:
                records.pop(next(iter(records)))
        return record

    def _to_author(
        self, group_id: str, author: str, event: dict[str, Any], text: Callable[[int], str]
    ) -> None:
        """Pass a delivery event to the author; ``text(v)`` is the message in version ``v``."""
        if author == self._device_id and group_id == self._group_id:
            if self._local_acks and self._on_delivery is not None:
                try:
                    self._on_delivery(event)
                except Exception:
                    logger.debug("delivery callback failed", exc_info=True)
            return
        with self._clients_lock:
            queues = [
                (self._clients.get(ws), self._ack_version_by_ws.get(ws, 1))
                for ws in self._ack_ws
                if self._group_by_ws.get(ws) == group_id and self._device_id_of(ws) == author
            ]
        for queue, v in queues:
            if queue is not None:
                queue.put_nowait(text(v))

    def _tell_held(self, group_id: str, version: StateVersion, waiting: set[str]) -> None:
        self._to_author(
            group_id,
            version.author,
            {"event": "held", "id": version, "waiting": sorted(waiting)},
            lambda v: encode_item_held(version, waiting, v=v),
        )

    def _tell_ack(self, group_id: str, version: StateVersion, device_id: str) -> None:
        self._to_author(
            group_id,
            version.author,
            {"event": "ack", "id": version, "from": device_id},
            lambda v: encode_item_ack(version, device_id, v=v),
        )

    def _handle_ack(self, group_id: str, version: StateVersion, device_id: str) -> None:
        """``device_id`` applied a clip. Pass it on; the first time, it is the arrival."""
        record = self._deliveries[group_id].get(version)
        if record is None or device_id == version.author:
            return
        first = device_id not in record["acked"]
        record["acked"].add(device_id)
        self._tell_ack(group_id, version, device_id)
        if not first:
            return
        now_ms = int(self._wall_clock() * 1000)
        common = {"mime": record["mime"], "nbytes": record["bytes"], "now_ms": now_ms, "item": item_id(version)}
        for who, direction, peers in (
            (device_id, "in", version.author),
            (version.author, "arrived", [device_id]),
        ):
            if who == self._device_id and group_id == self._group_id:
                self._notify_local_status(
                    {"event": "flow", "v": 1, "dir": direction,
                     ("from" if direction == "in" else "to"): peers, "mime": record["mime"],
                     "bytes": record["bytes"], "time": now_ms,
                     "item": common["item"], "clip": common["item"]}
                )
                continue
            if direction == "arrived" and not self._is_ack_device(group_id, who):
                continue
            with self._clients_lock:
                queues = [
                    self._clients.get(ws)
                    for ws in self._status_ws
                    if self._group_by_ws.get(ws) == group_id and self._device_id_of(ws) == who
                ]
            for queue in queues:
                if queue is not None:
                    queue.put_nowait(encode_status_flow(direction=direction, peers=peers, **common))

    def local_ack(self, version: StateVersion, group_id: str) -> None:
        """The hub's own device applied a clip."""
        loop = self._loop
        if loop is not None and loop.is_running() and self._device_id is not None:
            with contextlib.suppress(RuntimeError):
                loop.call_soon_threadsafe(self._handle_ack, group_id, version, self._device_id)

    def _resend(self, group_id: str, frame: StateFrame, payload: bytes, sender_ws: Any) -> None:
        """The author sent the stored clip again: whoever has not confirmed gets it again."""
        version = frame.version
        record = self._delivery(group_id, frame)
        waiting: set[str] = set()
        # A shorter "direct" list: a direct send failed (plan Part 1b-d). Then only the
        # devices dropped from it get the item now; the others are still downloading it.
        direct_now = tuple(frame.direct or ())
        top_up = frame.direct is not None and set(direct_now) != set(record["direct"])
        if top_up:
            record["direct"] = direct_now
            waiting |= record["sent_to"] - record["acked"]
        with self._clients_lock:
            targets = [
                (ws, self._clients.get(ws), self._device_id_of(ws))
                for ws in self._ack_ws
                if ws != sender_ws
                and ws in self._state_capable_ws
                and self._group_by_ws.get(ws) == group_id
                and not ws_is_closed(ws)
            ]
        for ws, queue, target in targets:
            if queue is None or target is None or target == version.author:
                continue
            if target in record["acked"] or not frame.via_hub(target):
                continue
            if top_up and self._already_sent_state(ws, frame.key, version):
                continue
            queue.put_nowait(payload)
            self._mark_sent_state(ws, frame.key, version)
            waiting.add(target)
        record["sent_to"] |= waiting
        own = self._device_id if group_id == self._group_id else None
        if (
            own is not None
            and own != version.author
            and self._local_acks
            and own not in record["acked"]
            and frame.via_hub(own)
        ):
            waiting.add(own)
            if top_up and own not in record["sent_to"] and self._on_state_won is not None:
                try:  # the hub's own device was dropped from "direct": give it the item
                    self._on_state_won(frame.key, version, frame.body, payload)
                except Exception:
                    pass
        # Confirmations first: the author may have missed them.
        for device_id in sorted(record["acked"]):
            self._tell_ack(group_id, version, device_id)
        self._tell_held(group_id, version, waiting)

    async def _touch_loop(self) -> None:
        """Keep ``last_seen`` of connected devices fresh, so a hub that dies while they
        are connected does not remember an old time."""
        while True:
            await asyncio.sleep(60.0)
            for group in self._groups:
                self._known[group.id].touch(self._online_ids(group.id))

    def drop_clients(self) -> None:
        """Close every connection, and keep listening.

        For a device that is no longer the hub: a client that does not run the election
        only looks for the hub again when its connection drops (B30).
        """
        loop = self._loop
        if loop is not None and loop.is_running() and not self._stopping:
            loop.call_soon_threadsafe(self._close_clients)

    def _close_clients(self) -> None:
        with self._clients_lock:
            clients = list(self._clients)
        for ws in clients:
            task = asyncio.create_task(ws.close(1001, "Not the hub"))
            self._closing.add(task)
            task.add_done_callback(self._closing.discard)

    def broadcast(
        self, payload: bytes | bytearray | memoryview, group_id: str | None = None
    ) -> None:
        """Broadcast hub-origin data to every connected client of the target group."""
        frame = bytes(payload)
        if group_id is None:
            if len(self._groups) == 1:
                target_group = self._groups[0].id
            else:
                raise ValueError(
                    "group_id is required for broadcast when multiple groups are served"
                )
        else:
            target_group = group_id

        loop = self._loop
        if loop is not None and loop.is_running():
            loop.call_soon_threadsafe(self._async_broadcast, frame, target_group)

    def _log_skew_warning(self, key: str, author: str, wall_ms: int, now_ms: int) -> None:
        now_s = self._wall_clock()
        lead_s = int((wall_ms - now_ms) / 1000)
        last_warn = self._last_skew_warn_by_author.get(author, 0.0)
        if now_s - last_warn >= 60.0:
            self._last_skew_warn_by_author[author] = now_s
            logger.warning(
                "rejected state %s from %s: version %d s ahead of local clock (max %d s)",
                key,
                author,
                lead_s,
                MAX_CLOCK_AHEAD_S,
            )

    def _already_sent_state(
        self, ws: Any, key: str, version: StateVersion
    ) -> bool:
        """True if this exact version is already on this client's wire."""
        sent = self._state_sent_versions.get(ws)
        return sent is not None and sent.get(key) == version

    def _mark_sent_state(self, ws: Any, key: str, version: StateVersion) -> None:
        self._state_sent_versions.setdefault(ws, {})[key] = version

    def submit_local_state(
        self,
        key: str,
        version: StateVersion,
        body: bytes,
        frame: bytes,
        group_id: str,
    ) -> int:
        """Forward a state frame to connected state-capable clients of group_id."""
        loop = self._loop
        if loop is None or not loop.is_running():
            return 0
        try:
            future = asyncio.run_coroutine_threadsafe(
                self._async_submit_local_state(key, version, frame, group_id), loop
            )
            return future.result(timeout=2.0)
        except Exception:
            return 0

    async def _async_submit_local_state(
        self, key: str, version: StateVersion, frame: bytes, group_id: str
    ) -> int:
        count = 0
        try:
            parsed = decode_state_frame_ex(frame)
        except ValueError:
            parsed = None
        if parsed is not None and parsed.is_event:
            return self._route_event(group_id, None, parsed, frame)
        delivered: list[str] = []
        with self._clients_lock:
            for other_ws, other_queue in list(self._clients.items()):
                if (
                    self._group_by_ws.get(other_ws) == group_id
                    and other_ws in self._state_capable_ws
                    and not ws_is_closed(other_ws)
                    and not self._already_sent_state(other_ws, key, version)
                ):
                    target_id = self._device_id_of(other_ws)
                    if parsed is not None and not parsed.addressed_to(target_id):
                        continue
                    other_queue.put_nowait(frame)
                    self._mark_sent_state(other_ws, key, version)
                    count += 1
                    if target_id is not None and target_id != version.author:
                        delivered.append(target_id)
        if parsed is not None and self._device_id is not None:
            confirms = {d for d in delivered if self._is_ack_device(group_id, d)}
            self._delivery(group_id, parsed)
            if self._local_acks:
                self._tell_held(group_id, parsed.version, confirms)
            self._emit_flow(group_id, self._device_id, None, parsed, delivered, confirms)
        return count

    def retransmit_local(self, frame: bytes, group_id: str) -> None:
        """The hub's own device sends its stored clip again."""
        loop = self._loop
        if loop is None or not loop.is_running():
            return
        try:
            parsed = decode_state_frame_ex(frame)
        except ValueError:
            return
        with contextlib.suppress(RuntimeError):
            loop.call_soon_threadsafe(self._resend, group_id, parsed, frame, None)

    def _async_broadcast(self, payload: bytes, target_group: str) -> None:
        wrapped: bytes | None = None
        with self._clients_lock:
            for ws, queue in list(self._clients.items()):
                if self._group_by_ws.get(ws) == target_group and not ws_is_closed(ws):
                    if ws in self._hello_by_ws:
                        if wrapped is None:
                            wrapped = wrap_data_envelope(self._device_id, payload)
                        queue.put_nowait(wrapped)
                    else:
                        queue.put_nowait(payload)

    def _broadcast_roster(self, group_id: str) -> None:
        """Broadcast updated roster to helloed clients of a given group."""
        loop = self._loop
        if loop is None or not loop.is_running():
            return
        try:
            current_loop = asyncio.get_running_loop()
        except RuntimeError:
            current_loop = None

        if current_loop is not loop:
            loop.call_soon_threadsafe(self._broadcast_roster, group_id)
            return

        roster_msg = encode_roster(self.roster(group_id))
        with self._clients_lock:
            for ws, hello in list(self._hello_by_ws.items()):
                if self._group_by_ws.get(ws) == group_id:
                    queue = self._clients.get(ws)
                    if queue is not None and not ws_is_closed(ws):
                        queue.put_nowait(roster_msg)

    def _run_loop(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        try:
            loop.run_until_complete(self._serve())
        except BaseException as exc:
            # start() waits on _started_event; never leave it waiting.
            if not self._started_event.is_set():
                self._start_error = exc
                self._started_event.set()
            raise
        finally:
            _cancel_pending_tasks(loop)
            with contextlib.suppress(Exception):
                loop.run_until_complete(loop.shutdown_asyncgens())
            loop.close()
            self._loop = None

    async def _serve(self) -> None:
        def authorize(auth: str | None) -> bool:
            if not isinstance(auth, str) or not auth.startswith("Bearer "):
                return False
            token_candidate = auth[7:]
            return any(
                hmac.compare_digest(token_candidate, g.token) for g in self._groups
            )

        try:
            # A test (or a real restart) may bind the same fixed port immediately
            # after the previous server stopped; the OS can still report
            # EADDRINUSE for a few milliseconds while the old listener unwinds.
            # Retry briefly so a stop/start cycle on one port is not a spurious
            # startup failure; a genuinely occupied port still raises after ~1 s.
            for attempt in range(20):
                try:
                    self._server = await ws_serve(
                        self._handler,
                        authorize=authorize,
                        host=self._host,
                        port=self._port,
                        max_size=self._max_frame_bytes,
                        ping_interval=None,
                        # 2026-12-18 fix run (D9): no permessage-deflate.  Clip bodies
                        # are encrypted, so they hardly shrink (ratio 0.76 on the base64
                        # text), yet the hub deflated every frame once per receiver: on
                        # the TV box about 1.8 MB/s, so ~8 s per receiver for an 8 MB
                        # photo, one receiver after another.  Compression is agreed per
                        # connection, so clients of any version just stop compressing;
                        # nothing on the wire format changes.  Undo: remove this line.
                        compression=None,
                    )
                    break
                except OSError as exc:
                    if exc.errno != errno.EADDRINUSE:
                        raise
                    if attempt == 19:
                        raise PortInUseError(self._port, "tcp", self._host) from None
                    await asyncio.sleep(0.05)
            if self._server.sockets:
                for sock in self._server.sockets:
                    self._bound_port = sock.getsockname()[1]
                    break
            self._running = True
            self._stopping = False
            self._stop_event = asyncio.Event()
            self._started_event.set()
        except BaseException as exc:
            self._start_error = exc
            self._started_event.set()
            return

        touch_task = asyncio.create_task(self._touch_loop())
        try:
            await self._stop_event.wait()
        finally:
            touch_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await touch_task
        await self._shutdown()
        self._running = False

    async def _shutdown(self) -> None:
        """Stop listening first, then close every connection, then the server.

        B14: closing the clients while the socket still listened let a member
        reconnect in between. websockets 10.4 then awaits
        ``asyncio.Server.wait_closed()`` before closing connections, and on
        Python 3.12 that call waits for every open connection, so ``stop()`` sat
        out its whole join timeout.
        """
        self._stopping = True
        server = self._server
        listener = getattr(server, "server", None)  # the asyncio.Server
        if listener is not None:
            listener.close()  # refuse new TCP connections from here on
        # Let connections accepted just before the close reach the library's
        # registry, so the sweep below sees them.
        await asyncio.sleep(0)

        with self._clients_lock:
            open_conns = set(self._clients.keys())
        open_conns.update(_server_connections(server))
        close_tasks = [
            asyncio.create_task(ws.close(1001, "Server shutdown"))
            for ws in open_conns
            if _ws_state_name(ws) not in ("CONNECTING", "CLOSED")
        ]
        if close_tasks:
            _done, pending = await asyncio.wait(close_tasks, timeout=_SHUTDOWN_STEP_TIMEOUT_S)
            for task in pending:
                task.cancel()

        # Connections still in their handshake get HTTP 503 from the library now
        # that the listener is closed. Anything that has not finished closing by
        # the deadline is aborted so wait_closed() cannot block.
        server.close()
        try:
            await asyncio.wait_for(
                asyncio.shield(server.wait_closed()), _SHUTDOWN_STEP_TIMEOUT_S
            )
        except asyncio.TimeoutError:
            stuck = [
                ws
                for ws in open_conns | set(_server_connections(server))
                if _ws_state_name(ws) != "CLOSED"
            ]
            logger.warning("hub stop: aborting %d connection(s) that did not close", len(stuck))
            for ws in stuck:
                transport = getattr(ws, "transport", None)
                if transport is not None:
                    transport.abort()
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(
                    asyncio.shield(server.wait_closed()), _SHUTDOWN_STEP_TIMEOUT_S
                )

    async def _client_sender(
        self, ws: Any, queue: asyncio.Queue[bytes | str]
    ) -> None:
        try:
            while True:
                msg = await queue.get()
                try:
                    await ws.send(msg)
                except Exception:
                    break
                finally:
                    queue.task_done()
        except asyncio.CancelledError:
            pass

    async def _handler(self, ws: Any, *args: Any) -> None:
        auth = ws_auth_header(ws)
        token_candidate = auth[7:] if isinstance(auth, str) and auth.startswith("Bearer ") else ""
        bound_group_id: str | None = None
        for g in self._groups:
            if hmac.compare_digest(token_candidate, g.token):
                bound_group_id = g.id
                break

        if bound_group_id is None:
            await ws.close(1008, "Unauthorized")
            return
        if self._stopping:
            # Got through just as shutdown began (B14): never register it.
            await ws.close(1001, "Server shutdown")
            return

        _watch_dead_peer(ws)
        queue: asyncio.Queue[bytes | str] = asyncio.Queue()
        with self._clients_lock:
            self._clients[ws] = queue
            self._group_by_ws[ws] = bound_group_id

        sender_task = asyncio.create_task(self._client_sender(ws, queue))
        try:
            async for message in ws:
                msg_len = (
                    len(message)
                    if isinstance(message, (bytes, bytearray, memoryview))
                    else len(message.encode("utf-8"))
                )
                if msg_len > self._max_frame_bytes:
                    await ws.close(1009, "Message too big")
                    break

                if isinstance(message, (bytes, bytearray, memoryview)):
                    payload = bytes(message)
                    if payload.startswith(STATE_MAGIC):
                        if self._on_state_stat is not None:
                            self._on_state_stat("received", 1)
                        try:
                            parsed = decode_state_frame_ex(payload)
                        except ValueError:
                            if self._on_state_stat is not None:
                                self._on_state_stat("rejected_invalid", 1)
                            continue
                        key, version, body = parsed.key, parsed.version, parsed.body

                        with self._clients_lock:
                            sender_hello = self._hello_by_ws.get(ws)
                        if sender_hello is None or version.author != sender_hello.device_id:
                            if self._on_state_stat is not None:
                                self._on_state_stat("rejected_invalid", 1)
                            continue

                        now_ms = int(self._wall_clock() * 1000)
                        if version.wall_ms > now_ms + MAX_CLOCK_AHEAD_S * 1000:
                            if self._on_state_stat is not None:
                                self._on_state_stat("rejected_skew", 1)
                            self._log_skew_warning(key, version.author, version.wall_ms, now_ms)
                            continue

                        if parsed.is_event:
                            self._route_event(bound_group_id, ws, parsed, payload)
                            continue

                        reg = self._state_registers.get(bound_group_id)
                        if reg is None:
                            continue

                        won = reg.merge(key, version, body, frame_bytes=payload)
                        if won:
                            forward_count = 0
                            delivered: list[str] = []
                            with self._clients_lock:
                                for other_ws, other_queue in list(self._clients.items()):
                                    if (
                                        other_ws != ws
                                        and self._group_by_ws.get(other_ws) == bound_group_id
                                        and other_ws in self._state_capable_ws
                                        and not ws_is_closed(other_ws)
                                        and not self._already_sent_state(
                                            other_ws, key, version
                                        )
                                    ):
                                        target_id = self._device_id_of(other_ws)
                                        # "to" lists who gets it; none means everyone.
                                        # "direct": the author sent it to them already.
                                        if not parsed.via_hub(target_id):
                                            continue
                                        other_queue.put_nowait(payload)
                                        self._mark_sent_state(other_ws, key, version)
                                        forward_count += 1
                                        # The author can have a second connection (an
                                        # old one not yet noticed dead): not a receiver.
                                        if target_id is not None and target_id != version.author:
                                            delivered.append(target_id)
                            # The hub's own device is a receiver too (it applies the frame
                            # only if it is addressed; the node checks that itself).
                            if (
                                self._device_id is not None
                                and self._group_id == bound_group_id
                                and parsed.via_hub(self._device_id)
                            ):
                                delivered.append(self._device_id)
                            confirms = {
                                d for d in delivered if self._is_ack_device(bound_group_id, d)
                            }
                            record = self._delivery(bound_group_id, parsed)
                            record["sent_to"] |= confirms
                            if ws in self._ack_ws:
                                self._tell_held(bound_group_id, version, confirms)
                            self._emit_flow(
                                bound_group_id, sender_hello.device_id, ws, parsed, delivered,
                                confirms,
                            )
                            if self._on_state_stat is not None and forward_count > 0:
                                self._on_state_stat("sent", forward_count)

                            if self._on_state_won is not None:
                                try:
                                    self._on_state_won(key, version, body, payload)
                                except Exception:
                                    pass
                        else:
                            if self._on_state_stat is not None:
                                self._on_state_stat("ignored", 1)
                            if ws in self._ack_ws:
                                stored = reg.get(key)
                                if stored is not None and stored.version == version:
                                    self._resend(bound_group_id, parsed, payload, ws)
                                elif stored is not None and stored.version > version:
                                    self._tell_held(bound_group_id, version, set())  # superseded
                        continue

                    with self._clients_lock:
                        sender_hello = self._hello_by_ws.get(ws)
                    sender_id = sender_hello.device_id if sender_hello is not None else None

                    # Notify hub's own application
                    if self._on_data is not None:
                        try:
                            self._on_data(sender_id, payload)
                        except Exception:
                            pass

                    # Forward to other clients in same group (no echo to sender)
                    wrapped: bytes | None = None
                    with self._clients_lock:
                        for other_ws, other_queue in list(self._clients.items()):
                            if (
                                other_ws != ws
                                and self._group_by_ws.get(other_ws) == bound_group_id
                                and not ws_is_closed(other_ws)
                            ):
                                if other_ws in self._hello_by_ws:
                                    if wrapped is None:
                                        wrapped = wrap_data_envelope(sender_id, payload)
                                    other_queue.put_nowait(wrapped)
                                else:
                                    other_queue.put_nowait(payload)
                elif isinstance(message, str):
                    try:
                        data = json.loads(message)
                        is_json = True
                    except Exception:
                        is_json = False

                    if is_json and isinstance(data, dict) and "type" in data:
                        msg_type = data.get("type")
                        if msg_type == CONTROL_HELLO:
                            try:
                                hello = decode_hello(data)
                            except Exception:
                                continue
                            if hello.group_id != bound_group_id:
                                with self._clients_lock:
                                    self._hello_by_ws.pop(ws, None)
                                await ws.close(1008, "Group mismatch")
                                break
                            with self._clients_lock:
                                self._hello_by_ws[ws] = hello
                            self._known[bound_group_id].observe(hello.device_id, hello.name, hello.kind)
                            self._broadcast_roster(bound_group_id)
                            self._broadcast_status_roster(bound_group_id)
                        elif msg_type == CONTROL_LEAVING:
                            with self._clients_lock:
                                removed = self._hello_by_ws.pop(ws, None)
                            if removed is not None:
                                self._known[bound_group_id].mark_seen(removed.device_id)
                                self._broadcast_roster(bound_group_id)
                                self._broadcast_status_roster(bound_group_id)
                        elif msg_type == CONTROL_STATUS_SUB:
                            # Opt-in to the status feed; needs a hello first (we must know who).
                            if ws in self._hello_by_ws:
                                known = data.get("known")
                                changed = False
                                if isinstance(known, list):
                                    changed = self._known[bound_group_id].merge(
                                        known[:MAX_KNOWN_DEVICES]
                                    )
                                with self._clients_lock:
                                    self._status_ws.add(ws)
                                if changed:
                                    self._broadcast_status_roster(bound_group_id)
                                else:
                                    self._send_status_roster(bound_group_id, ws, queue)
                        elif msg_type == CONTROL_ACK_SUB:
                            wanted = data.get("v")
                            if (
                                ws in self._hello_by_ws
                                and type(wanted) is int
                                and wanted >= 1
                            ):
                                agreed = min(wanted, ACK_VERSION)
                                with self._clients_lock:
                                    self._ack_ws.add(ws)
                                    self._ack_version_by_ws[ws] = agreed
                                queue.put_nowait(encode_ack_ready(agreed))
                        elif msg_type in ACK_TYPES:
                            acked = parse_item_id(data.get("id"))
                            device_id = self._device_id_of(ws)
                            if acked is not None and device_id is not None and ws in self._ack_ws:
                                self._handle_ack(bound_group_id, acked, device_id)
                        elif msg_type == CONTROL_STATE_SYNC:
                            with self._clients_lock:
                                self._state_capable_ws.add(ws)
                            reg = self._state_registers.get(bound_group_id)
                            if reg is not None:
                                snapshot_count = 0
                                for key, entry in reg.items():
                                    if (
                                        entry.frame_bytes is not None
                                        and not self._already_sent_state(
                                            ws, key, entry.version
                                        )
                                    ):
                                        # A clip addressed to other devices is not for this one.
                                        try:
                                            held = decode_state_frame_ex(entry.frame_bytes)
                                        except ValueError:
                                            held = None
                                        if held is not None and not held.addressed_to(
                                            self._device_id_of(ws)
                                        ):
                                            continue
                                        queue.put_nowait(entry.frame_bytes)
                                        self._mark_sent_state(ws, key, entry.version)
                                        snapshot_count += 1
                                if self._on_state_stat is not None and snapshot_count > 0:
                                    self._on_state_stat("sent", snapshot_count)
                            self._flush_outbox(bound_group_id, ws, queue)
                        else:
                            # Malformed / unknown control text is ignored
                            pass
                    else:
                        # Non-control text frame: forward to un-helloed clients only in same group
                        with self._clients_lock:
                            is_helloed = ws in self._hello_by_ws
                            if not is_helloed:
                                for other_ws, other_queue in list(self._clients.items()):
                                    if (
                                        other_ws != ws
                                        and self._group_by_ws.get(other_ws) == bound_group_id
                                        and other_ws not in self._hello_by_ws
                                        and not ws_is_closed(other_ws)
                                    ):
                                        other_queue.put_nowait(message)
        except websockets.exceptions.ConnectionClosed:
            pass
        except Exception:
            pass
        finally:
            with self._clients_lock:
                self._clients.pop(ws, None)
                had_hello = self._hello_by_ws.pop(ws, None)
                self._group_by_ws.pop(ws, None)
                self._state_capable_ws.discard(ws)
                self._state_sent_versions.pop(ws, None)
                self._status_ws.discard(ws)
                self._ack_ws.discard(ws)
                self._ack_version_by_ws.pop(ws, None)
            sender_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await sender_task
            if had_hello is not None:
                self._known[bound_group_id].mark_seen(had_hello.device_id)
            if had_hello is not None and self._running:
                self._broadcast_roster(bound_group_id)
                self._broadcast_status_roster(bound_group_id)
