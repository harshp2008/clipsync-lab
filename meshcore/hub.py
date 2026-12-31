"""Generic WebSocket hub server for meshcore."""

from __future__ import annotations

import asyncio
import contextlib
import errno
import hmac
from http import HTTPStatus
import json
import logging
import secrets
import socket
import threading
import time
from typing import Any, Callable, Iterable

import websockets

from meshcore.addressing import PortInUseError
from meshcore.coming import (
    PHASE_FORWARDING,
    PHASE_SENDING,
    REASON_REJECTED,
    REASON_SUPERSEDED,
    Announced,
    decode_coming,
    encode_coming_ready,
    encode_state_coming,
    encode_state_dropped,
)
from meshcore.delivery import (
    clip_id,
    encode_ack_ready,
    encode_clip_ack,
    encode_clip_held,
    parse_clip_id,
)
from meshcore.config import DEFAULT_MAX_FRAME_BYTES, GroupConfig
from meshcore.crypto import verify_signature
from meshcore.link import (
    ws_auth_header,
    ws_is_closed,
    ws_limit_size,
    ws_path,
    ws_remote_host,
    ws_serve,
)
from meshcore.rendezvous import (
    FIRST_MESSAGE_S,
    MAX_JOINER_MESSAGE_CHARS,
    ROOM_LIFETIME_S,
    PairBroker,
)
from meshcore.coordination import (
    MAX_CLOCK_AHEAD_S,
    MAX_STATE_KEYS_PER_GROUP,
    StateRegister,
    StateVersion,
    order,
)
from meshcore.members import LogError, MemberLog, MemberStore, group_challenge, token_hash
from meshcore.messages import (
    ACK_VERSION,
    COMING_VERSION,
    CONTROL_ACK_SUB,
    CONTROL_CLIP_ACK,
    CONTROL_GROUP_HEAD,
    CONTROL_GROUP_HELLO,
    CONTROL_GROUP_LOG,
    CONTROL_GROUP_SUB,
    CONTROL_COMING_SUB,
    CONTROL_STATE_COMING,
    CONTROL_HELLO,
    CONTROL_LEAVING,
    CONTROL_PAIR_SEND,
    CONTROL_PAIR_SUB,
    CONTROL_STATE_SYNC,
    CONTROL_STATUS_SUB,
    GROUP_PATH,
    PAIR_PATH,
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

_LOCAL_MEMBER = "local"  # the hub's own device, as a member of the pair broker

__all__ = [
    "DEFAULT_MAX_FRAME_BYTES",
    "HubServer",
    "RELAY_MAX_FRAME_BYTES",
]


# After a new group key: how long connections with the old token stay, so that the new
# device list on their queue still goes out.
_OLD_TOKEN_GRACE_S = 1.0
# Limits of the /group path, which needs no token.
_MAX_GROUP_REQUESTS = 8
_GROUP_REQUEST_S = 10.0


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
        on_pair: Callable[[dict[str, Any]], None] | None = None,
        members: dict[str, MemberStore] | None = None,
        first_log: Callable[[MemberLog], bool] | None = None,
        on_coming: Callable[[dict[str, Any]], None] | None = None,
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
        self._local_acks: bool = local_acks
        self._on_delivery = on_delivery
        self._deliveries: dict[str, dict[StateVersion, dict[str, Any]]] = {
            g.id: {} for g in self._groups
        }

        # New devices waiting to join (docs/design/easy-setup.md). Touched only on the
        # loop thread. The hub's own device gets its events through on_pair.
        self._pair = PairBroker()
        self._on_pair = on_pair

        # The signed device list of each group (meshcore.members). Once a group has one,
        # its newest token decides who gets in, not the configured one.
        self._members: dict[str, MemberStore] = {g.id: MemberStore(g.id) for g in self._groups}
        if members is not None:
            self._members.update(members)
        self._first_log = first_log
        self._member_callbacks: list[tuple[MemberStore, Any]] = []
        self._group_ws: set[Any] = set()
        # Connections made with a token that was replaced since: about to be closed.
        self._stale_ws: set[Any] = set()
        self._group_requests = 0
        # Devices that asked to be listed (None: the hub's own): (group, message).
        self._askers: dict[Any, tuple[str, str]] = {}
        # Early signal (meshcore.coming, docs/design/incoming-status-feed.md): the members
        # that opted in, the versions announced per group whose frame has not come yet, and
        # the callback that serves the hub's own device.
        self._coming_ws: set[Any] = set()
        self._announced: dict[str, Announced] = {g.id: Announced() for g in self._groups}
        self._on_coming = on_coming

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
        if self._start_error is None:
            for group in self._groups:
                store = self._members[group.id]

                def changed(old: MemberLog, new: MemberLog, group_id: str = group.id) -> None:
                    self._from_any_thread(self._members_changed, group_id, old, new)

                store.on_change(changed)
                self._member_callbacks.append((store, changed))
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
            for store, callback in self._member_callbacks:
                store.off_change(callback)
            self._member_callbacks.clear()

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
                self._group_ws.clear()
                self._askers.clear()
                self._stale_ws.clear()

    # -- the device list (meshcore.members) --------------------------------------------

    def _from_any_thread(self, call: Callable[..., None], *args: Any) -> None:
        loop = self._loop
        if loop is not None and loop.is_running():
            with contextlib.suppress(RuntimeError):
                loop.call_soon_threadsafe(call, *args)

    def _group_of_token(self, auth: str | None) -> str | None:
        """The group whose current token an Authorization header carries."""
        if not isinstance(auth, str) or not auth.startswith("Bearer "):
            return None
        token = auth[7:].encode("utf-8", "replace")
        for g in self._groups:
            newest = self._members[g.id].log.token_hash
            if newest is None:
                same = hmac.compare_digest(token, g.token.encode("utf-8"))
            else:
                same = hmac.compare_digest(token_hash(auth[7:]), newest)
            if same:
                return g.id
        return None

    def _log_text(self, group_id: str) -> str:
        log = self._members[group_id].log
        return json.dumps({"type": CONTROL_GROUP_LOG, "v": 1, "entries": log.entries}, separators=(",", ":"))

    def _offer_log(self, group_id: str, entries: Any) -> bool:
        """A member's device list. True when it carried ours on (everyone is told then)."""
        if not isinstance(entries, list):
            return False
        configured = next(token_hash(g.token) for g in self._groups if g.id == group_id)
        first = self._first_log or (lambda log: configured in log.tokens)
        try:
            return self._members[group_id].offer(entries, first=first)
        except LogError as exc:
            logger.warning("device list for %s refused: %s", group_id, exc)
            return False

    def _group_message(self, ws: Any, group_id: str, kind: str, data: dict[str, Any], queue: Any) -> None:
        store = self._members[group_id]
        if kind == CONTROL_GROUP_SUB:
            self._group_ws.add(ws)
            log = store.log
            if len(log) and data.get("head") != log.head:
                queue.put_nowait(self._log_text(group_id))
            else:
                queue.put_nowait(json.dumps(
                    {"type": CONTROL_GROUP_HEAD, "v": 1, "n": len(log), "head": log.head},
                    separators=(",", ":"),
                ))
            # Whoever waits to be listed: maybe this one can do it.
            for asker, (asked_group, text) in self._askers.items():
                if asker != ws and asked_group == group_id:
                    queue.put_nowait(text)
        elif kind == CONTROL_GROUP_LOG:
            if not self._offer_log(group_id, data.get("entries")):
                queue.put_nowait(self._log_text(group_id))
        elif kind == CONTROL_GROUP_HELLO:
            text = json.dumps(
                {"type": CONTROL_GROUP_HELLO, "v": 1, "info": data.get("info"), "p": data.get("p")},
                separators=(",", ":"),
            )
            if len(text) > MAX_JOINER_MESSAGE_CHARS:
                return
            self._askers[ws] = (group_id, text)
            self._pass_asker_on(ws)

    def _pass_asker_on(self, ws: Any) -> None:
        """Tell the others that a device (None: the hub's own) asks to be listed."""
        group_id, text = self._askers[ws]
        for other in list(self._group_ws):
            target = self._clients.get(other)
            if other != ws and target is not None and self._group_by_ws.get(other) == group_id:
                target.put_nowait(text)
        if ws is not None and self._device_id is not None and self._group_id == group_id:
            self._local_pair_event(text)

    def ask_to_be_listed_local(self, info: str, proof: str) -> None:
        """The hub's own device asks the members to put it in the list."""
        message = {"info": info, "p": proof}
        self._from_any_thread(
            self._group_message, None, self._group_id, CONTROL_GROUP_HELLO, message, None
        )

    def _members_changed(self, group_id: str, old: MemberLog, new: MemberLog) -> None:
        """Pass a new device list on; after a new key, shut the old token out."""
        rekeyed = bool(old.tokens) and new.token_hash != old.token_hash
        # A list that arrives whole (this hub had none) can already hold a new token.
        rekeyed = rekeyed or (not old.tokens and len(new.tokens) > 1)
        with self._clients_lock:
            clients = {ws: q for ws, q in self._clients.items() if self._group_by_ws.get(ws) == group_id}
        gone = {ws for ws in clients if (self._device_id_of(ws) or "") in new.removed}
        text = self._log_text(group_id)
        for ws, queue in clients.items():
            if ws in self._group_ws and ws not in gone:
                queue.put_nowait(text)
        if None in self._askers and self._group_id == group_id:
            # The hub's own device asked for this new list before the others had it.
            if self._device_id in new.devices:
                del self._askers[None]
            else:
                self._pass_asker_on(None)
        if not rekeyed:
            return
        logger.info("the key of group %s was replaced", group_id)
        if self._device_id is None:
            # A relay holds clips it cannot read; nobody can any more. (The hub's own
            # device keeps its register and encrypts it again, see Node.)
            self._state_registers[group_id] = StateRegister(MAX_STATE_KEYS_PER_GROUP)
            self._deliveries[group_id].clear()
        self._stale_ws |= set(clients)
        self._close_soon(gone, 0.0)
        # The others have the list on their queue: they come back with the new token.
        self._close_soon(set(clients) - gone, _OLD_TOKEN_GRACE_S)

    def _close_soon(self, clients: set[Any], delay: float) -> None:
        async def close(ws: Any) -> None:
            await asyncio.sleep(delay)
            with contextlib.suppress(Exception):
                await ws.close(1008, "The group's key was replaced")

        for ws in clients:
            task = asyncio.create_task(close(ws))
            self._closing.add(task)
            task.add_done_callback(self._closing.discard)

    async def _group_handler(self, ws: Any) -> None:
        """A listed device whose token was replaced while it was away (``/group``).

        It proves itself with its own key, gets the list, and may send a longer one. A
        device that was taken out gets the list up to that point, so it knows.
        """
        if self._stopping or self._group_requests >= _MAX_GROUP_REQUESTS:
            await ws.close(1013, "busy")
            return
        self._group_requests += 1
        try:
            await asyncio.wait_for(self._group_exchange(ws), _GROUP_REQUEST_S)
            await ws.close(1000, "")
        except Exception:  # a timeout, a closed connection, or nonsense
            logger.debug("group request failed", exc_info=True)
            with contextlib.suppress(Exception):
                await ws.close(1008, "invalid request")
        finally:
            self._group_requests -= 1

    async def _group_exchange(self, ws: Any) -> None:
        ws_limit_size(ws, MAX_JOINER_MESSAGE_CHARS)
        nonce = secrets.token_hex(32)
        await ws.send(json.dumps({"type": "group_challenge", "v": 1, "nonce": nonce}))
        asked = json.loads(await ws.recv())
        group_id, key = asked["group"], asked["key"]
        store = self._members[group_id]
        log = store.log
        until = log.removal_of(key)
        if until is None and log.device_by_key(key) is None:
            await ws.send(json.dumps({"type": "group_unknown", "v": 1}))
            return
        if not verify_signature(key, asked["sig"], group_challenge(group_id, nonce)):
            raise ValueError("bad signature")
        entries = log.entries if until is None else log.entries[:until]
        await ws.send(json.dumps({"type": CONTROL_GROUP_LOG, "v": 1, "entries": entries}))
        if until is not None:
            return
        ws_limit_size(ws, self._max_frame_bytes)
        more = json.loads(await ws.recv())
        if isinstance(more, dict) and more.get("type") == CONTROL_GROUP_LOG:
            self._offer_log(group_id, more.get("entries"))
        await ws.send(json.dumps({"type": "group_done", "v": 1}))

    # -- joining with a code (meshcore.rendezvous) ------------------------------------

    def _local_pair_event(self, text: str) -> None:
        if self._on_pair is None:
            return
        try:
            self._on_pair(json.loads(text))
        except Exception:
            logger.debug("pair callback failed", exc_info=True)

    def pair_send_local(self, room: str, msg: dict[str, Any]) -> None:
        """The hub's own device answers a waiting device. Never raises."""
        loop = self._loop
        if loop is not None and loop.is_running():
            with contextlib.suppress(RuntimeError):
                loop.call_soon_threadsafe(self._pair.from_member, _LOCAL_MEMBER, room, msg)

    async def _pair_handler(self, ws: Any) -> None:
        """A new device's request on ``/pair``: no token, everything limited."""
        if self._stopping:
            await ws.close(1001, "Server shutdown")
            return
        ws_limit_size(ws, MAX_JOINER_MESSAGE_CHARS)
        queue: asyncio.Queue[bytes | str] = asyncio.Queue()
        sender_task = asyncio.create_task(self._client_sender(ws, queue))
        loop = asyncio.get_running_loop()
        try:
            try:
                first = await asyncio.wait_for(ws.recv(), FIRST_MESSAGE_S)
            except Exception:
                return
            why = self._pair.open(ws, ws_remote_host(ws), first, queue.put_nowait)
            if why is not None:
                await ws.close(1008, why)
                return
            deadline = loop.time() + ROOM_LIFETIME_S
            while True:
                remaining = deadline - loop.time()
                if remaining <= 0:
                    break
                try:
                    text = await asyncio.wait_for(ws.recv(), remaining)
                except asyncio.TimeoutError:
                    break
                if not self._pair.from_joiner(ws, text):
                    break
            await ws.close(1000, "")
        except websockets.exceptions.ConnectionClosed:
            pass
        except Exception:
            logger.debug("pair connection failed", exc_info=True)
        finally:
            self._pair.joiner_gone(ws)
            # Let what was queued for it (a last grant) go out before the sender stops.
            with contextlib.suppress(Exception):
                await asyncio.wait_for(queue.join(), 2.0)
            sender_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await sender_task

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
                "clip": clip_id(frame.version),
                "confirms": [d for d in delivered if d in confirms],
            }
        if sender_id == self._device_id:
            self._notify_local_status(
                {"event": "flow", "v": 1, "dir": "out", "to": list(delivered),
                 "mime": frame.mime, "bytes": nbytes, "time": now_ms, **extra}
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
                "mime": frame.mime, "bytes": len(frame.body), "acked": set()
            }
            while len(records) > _MAX_DELIVERIES:
                records.pop(next(iter(records)))
        return record

    def _to_author(self, group_id: str, author: str, event: dict[str, Any], text: str) -> None:
        if author == self._device_id and group_id == self._group_id:
            if self._local_acks and self._on_delivery is not None:
                try:
                    self._on_delivery(event)
                except Exception:
                    logger.debug("delivery callback failed", exc_info=True)
            return
        with self._clients_lock:
            queues = [
                self._clients.get(ws)
                for ws in self._ack_ws
                if self._group_by_ws.get(ws) == group_id and self._device_id_of(ws) == author
            ]
        for queue in queues:
            if queue is not None:
                queue.put_nowait(text)

    def _tell_held(self, group_id: str, version: StateVersion, waiting: set[str]) -> None:
        self._to_author(
            group_id,
            version.author,
            {"event": "held", "id": version, "waiting": sorted(waiting)},
            encode_clip_held(version, waiting),
        )

    def _tell_ack(self, group_id: str, version: StateVersion, device_id: str) -> None:
        self._to_author(
            group_id,
            version.author,
            {"event": "ack", "id": version, "from": device_id},
            encode_clip_ack(version, device_id),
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
        common = {"mime": record["mime"], "nbytes": record["bytes"], "now_ms": now_ms, "clip": clip_id(version)}
        for who, direction, peers in (
            (device_id, "in", version.author),
            (version.author, "arrived", [device_id]),
        ):
            if who == self._device_id and group_id == self._group_id:
                self._notify_local_status(
                    {"event": "flow", "v": 1, "dir": direction,
                     ("from" if direction == "in" else "to"): peers, "mime": record["mime"],
                     "bytes": record["bytes"], "time": now_ms, "clip": common["clip"]}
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
            if target in record["acked"] or not frame.addressed_to(target):
                continue
            self._put_state(ws, queue, payload, frame)
            self._mark_sent_state(ws, frame.key, version)
            waiting.add(target)
        own = self._device_id if group_id == self._group_id else None
        if (
            own is not None
            and own != version.author
            and self._local_acks
            and own not in record["acked"]
            and frame.addressed_to(own)
        ):
            waiting.add(own)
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

    # -- early signal --------------------------------------------------------------

    def _put_state(self, ws: Any, queue: Any, payload: bytes, frame: StateFrame | None) -> None:
        """Queue a state frame for ``ws``, announced first (phase ``forwarding``) to a
        member that opted in, so it knows the frame is on its way before it arrives."""
        if frame is not None and ws in self._coming_ws:
            queue.put_nowait(
                encode_state_coming(
                    frame.key, frame.version, len(payload), mime=frame.mime, to=frame.to,
                    phase=PHASE_FORWARDING,
                )
            )
        queue.put_nowait(payload)

    def _own_device_in(self, group_id: str) -> str | None:
        return self._device_id if group_id == self._group_id else None

    def _tell_local_coming(self, event: dict[str, Any]) -> None:
        if self._on_coming is not None:
            try:
                self._on_coming(event)
            except Exception:
                logger.debug("coming callback failed", exc_info=True)

    def _handle_state_coming(self, group_id: str, ws: Any, data: dict[str, Any]) -> None:
        """An author says it is about to upload a state frame: tell its receivers now."""
        with self._clients_lock:
            sender_hello = self._hello_by_ws.get(ws)
        event = decode_coming(CONTROL_STATE_COMING, data)
        if sender_hello is None or event is None or event["phase"] != PHASE_SENDING:
            return
        key, version = event["key"], event["version"]
        if version.author != sender_hello.device_id:
            return  # same author check as for state frames
        now_ms = int(self._wall_clock() * 1000)
        if version.wall_ms > now_ms + MAX_CLOCK_AHEAD_S * 1000:
            return  # its frame would be refused
        if event["wire_bytes"] > self._max_frame_bytes:
            return  # too big: the connection is closed when it comes
        reg = self._state_registers.get(group_id)
        stored = reg.get(key) if reg is not None else None
        if stored is not None and stored.version >= version:
            return  # it would not be forwarded: nobody needs to wait for it
        to = event["to"]

        def addressed(device_id: str | None) -> bool:
            return to is None or (device_id is not None and device_id in to)

        text = encode_state_coming(
            key, version, event["wire_bytes"], mime=event["mime"], to=to, phase=PHASE_SENDING
        )
        told: set[str] = set()
        with self._clients_lock:
            for other_ws in list(self._coming_ws):
                target = self._device_id_of(other_ws)
                queue = self._clients.get(other_ws)
                if (
                    other_ws is ws
                    or queue is None
                    or target is None
                    or target == version.author
                    or self._group_by_ws.get(other_ws) != group_id
                    or ws_is_closed(other_ws)
                    or not addressed(target)
                ):
                    continue
                queue.put_nowait(text)
                told.add(target)
        own = self._own_device_in(group_id)
        if own is not None and own != version.author and addressed(own) and self._on_coming:
            told.add(own)
            self._tell_local_coming({**event, "phase": PHASE_SENDING})
        if told:
            self._announced[group_id].add(key, version, told)

    def _tell_dropped(self, group_id: str, key: str, version: StateVersion, reason: str) -> None:
        """The announced ``version`` will not come: tell the devices that were told of it."""
        told = self._announced[group_id].pop(key, version)
        if not told:
            return
        own = self._own_device_in(group_id)
        if own is not None and own in told:
            self._tell_local_coming(
                {"event": "dropped", "key": key, "version": version, "reason": reason}
            )
        text = encode_state_dropped(key, version, reason)
        with self._clients_lock:
            queues = [
                self._clients.get(ws)
                for ws in self._coming_ws
                if self._group_by_ws.get(ws) == group_id and self._device_id_of(ws) in told
            ]
        for queue in queues:
            if queue is not None:
                queue.put_nowait(text)

    def announced_count(self, group_id: str, author: str | None = None) -> int:
        """How many announced versions wait for their frame (for tests and diagnostics)."""
        announced = self._announced.get(group_id)
        return announced.count(author) if announced is not None else 0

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
                    self._put_state(other_ws, other_queue, frame, parsed)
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
            return self._group_of_token(auth) is not None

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
                        open_paths=frozenset({PAIR_PATH, GROUP_PATH}),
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
            if self._on_pair is not None:
                self._pair.subscribe(_LOCAL_MEMBER, self._local_pair_event)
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
        if ws_path(ws) == PAIR_PATH:
            await self._pair_handler(ws)
            return
        if ws_path(ws) == GROUP_PATH:
            await self._group_handler(ws)
            return
        bound_group_id = self._group_of_token(ws_auth_header(ws))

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
                if ws in self._stale_ws:
                    continue  # its token was replaced; it is being closed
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
                            self._tell_dropped(bound_group_id, key, version, REASON_REJECTED)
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
                                        if not parsed.addressed_to(target_id):
                                            continue
                                        self._put_state(other_ws, other_queue, payload, parsed)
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
                                and parsed.addressed_to(self._device_id)
                            ):
                                delivered.append(self._device_id)
                            confirms = {
                                d for d in delivered if self._is_ack_device(bound_group_id, d)
                            }
                            self._delivery(bound_group_id, parsed)
                            if ws in self._ack_ws:
                                self._tell_held(bound_group_id, version, confirms)
                            self._emit_flow(
                                bound_group_id, sender_hello.device_id, ws, parsed, delivered,
                                confirms,
                            )
                            if self._on_state_stat is not None and forward_count > 0:
                                self._on_state_stat("sent", forward_count)
                            self._announced[bound_group_id].pop(key, version)

                            if self._on_state_won is not None:
                                try:
                                    self._on_state_won(key, version, body, payload)
                                except Exception:
                                    pass
                        else:
                            if self._on_state_stat is not None:
                                self._on_state_stat("ignored", 1)
                            stored = reg.get(key)
                            if stored is not None and stored.version > version:
                                self._tell_dropped(
                                    bound_group_id, key, version, REASON_SUPERSEDED
                                )
                            if ws in self._ack_ws:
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
                                with self._clients_lock:
                                    self._ack_ws.add(ws)
                                queue.put_nowait(encode_ack_ready(min(wanted, ACK_VERSION)))
                        elif msg_type == CONTROL_PAIR_SUB:
                            if ws in self._hello_by_ws:
                                self._pair.subscribe(ws, queue.put_nowait)
                        elif msg_type == CONTROL_PAIR_SEND:
                            if ws in self._hello_by_ws:
                                self._pair.from_member(ws, data.get("room"), data.get("msg"))
                        elif msg_type in (CONTROL_GROUP_SUB, CONTROL_GROUP_LOG, CONTROL_GROUP_HELLO):
                            if ws in self._hello_by_ws:
                                self._group_message(ws, bound_group_id, msg_type, data, queue)
                        elif msg_type == CONTROL_COMING_SUB:
                            wanted = data.get("v")
                            if (
                                ws in self._hello_by_ws
                                and type(wanted) is int
                                and wanted >= 1
                            ):
                                with self._clients_lock:
                                    self._coming_ws.add(ws)
                                queue.put_nowait(
                                    encode_coming_ready(min(wanted, COMING_VERSION))
                                )
                        elif msg_type == CONTROL_STATE_COMING:
                            self._handle_state_coming(bound_group_id, ws, data)
                        elif msg_type == CONTROL_CLIP_ACK:
                            acked = parse_clip_id(data.get("id"))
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
                                        self._put_state(ws, queue, entry.frame_bytes, held)
                                        self._mark_sent_state(ws, key, entry.version)
                                        snapshot_count += 1
                                if self._on_state_stat is not None and snapshot_count > 0:
                                    self._on_state_stat("sent", snapshot_count)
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
                self._group_ws.discard(ws)
                self._askers.pop(ws, None)
                self._stale_ws.discard(ws)
                self._coming_ws.discard(ws)
            self._pair.member_gone(ws)
            sender_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await sender_task
            if had_hello is not None:
                self._known[bound_group_id].mark_seen(had_hello.device_id)
            if had_hello is not None and self._running:
                self._broadcast_roster(bound_group_id)
                self._broadcast_status_roster(bound_group_id)
