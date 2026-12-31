"""Node facade tying hub server, election, and link transport together."""

from __future__ import annotations

import ipaddress
import json
import logging
import queue
import re
from pathlib import Path
import threading
import time
from typing import Any, Callable, Iterable
import urllib.parse

from meshcore.addressing import (
    LastGoodStore,
    default_state_dir,
    ordered_addresses,
    parse_address,
)
from meshcore.coming import PHASE_SENDING, encode_coming_sub, encode_state_coming
from meshcore.config import MeshConfig, PeerConfig, format_ws_url
from meshcore.coordination import (
    HLC,
    MAX_CLOCK_AHEAD_S,
    MAX_STATE_KEYS_PER_GROUP,
    MAX_STATE_PAYLOAD_BYTES,
    StateEntry,
    StateRegister,
    StateStats,
    StateVersion,
    is_valid_state_key,
    order,
)
from meshcore.crypto import GroupCipher, MeshCryptoError
from meshcore.delivery import (
    RECONNECT,
    RETRANSMIT,
    DeliveryTracker,
    encode_ack_sub,
    encode_clip_ack,
)
from meshcore.discovery import (
    Discovery,
    DiscoverySocket,
    create_udp_socket,
)
from meshcore.election import Election
from meshcore.hub import HubServer
from meshcore.link import Link, LinkError, probe_hub
from meshcore.membership import Membership
from meshcore.messages import (
    CONTROL_GROUP_HEAD,
    CONTROL_GROUP_HELLO,
    CONTROL_GROUP_LOG,
    CONTROL_PAIR_MSG,
    CONTROL_PAIR_SEND,
    CONTROL_PAIR_SUB,
    CONTROL_PAIR_WAITING,
    Hello,
    STATE_MAGIC,
    decode_state_frame_ex,
    encode_state_frame,
    encode_state_sync,
)
from meshcore.pairing import ROLE_DEVICE, Approver, PairingError

from meshcore.status import (
    ROLE_DEVICE_HUB,
    ROLE_RELAY,
    KnownDevices,
    encode_status_sub,
)

__all__ = ["Node", "NodeError"]

logger = logging.getLogger("meshcore.node")

_PAIR_SUB = json.dumps({"type": CONTROL_PAIR_SUB, "v": 1}, separators=(",", ":"))

# Seconds between a member's pings to its hub (a dead link is noticed after three of these).
LINK_KEEPALIVE_S = 20.0


class NodeError(Exception):
    """Exception raised for node operations when no route exists or link fails."""


def _extract_host(address: str) -> str:
    addr = address.strip()
    if not (addr.startswith("ws://") or addr.startswith("wss://")):
        addr = f"ws://{addr}"
    parsed = urllib.parse.urlsplit(addr)
    return parsed.hostname or ""


def _is_loopback(host: str) -> bool:
    h = host.strip().lower()
    if h == "localhost":
        return True
    try:
        ip = ipaddress.ip_address(h)
        return ip.is_loopback
    except ValueError:
        return False


class Node(Membership):
    """Facade managing elected hub role, client link, and payload routing."""

    def __init__(
        self,
        config: MeshConfig,
        *,
        can_reach: Callable[[str, str], bool] | None = None,
        clock: Callable[[], float] | None = None,
        wall_clock: Callable[[], float] | None = None,
        probe_url: Callable[[str, float], bool] | None = None,
        discovery_socket_factory: Callable[[], DiscoverySocket] | None = None,
    ) -> None:
        self._config: MeshConfig = config
        self._can_reach: Callable[[str, str], bool] = (
            can_reach if can_reach is not None else (lambda a, b: True)
        )
        self._clock: Callable[[], float] | None = clock
        self._wall_clock: Callable[[], float] = wall_clock if wall_clock is not None else time.time
        self._hlc = HLC(self._config.device_id, wall_clock=self._wall_clock)
        self._state_register = StateRegister(MAX_STATE_KEYS_PER_GROUP)
        self._probe_url: Callable[[str, float], bool] = (
            probe_url
            if probe_url is not None
            else (
                lambda url, timeout: probe_hub(
                    url, self._config.token, timeout, lambda: self._refused(url)
                )
            )
        )
        # An injected probe replaces the whole check, the one on the open link included.
        self._check_link: bool = probe_url is None
        self._discovery_socket_factory: Callable[[], DiscoverySocket] | None = (
            discovery_socket_factory
        )
        self._peer_by_id: dict[str, PeerConfig] = {
            p.device_id: p for p in config.peers
        }

        state_dir = (
            Path(config.state_dir).expanduser()
            if config.state_dir is not None
            else default_state_dir()
        )
        self._init_members(state_dir)
        config = self._config  # maybe with a newer token and key
        self._last_good: LastGoodStore = LastGoodStore(state_dir / "last_good.json")
        self._discovery: Discovery | None = None

        # Status feed: the devices this group has seen (with their colours), kept on
        # disk. A member keeps a copy of what the hub tells it, so that if it becomes
        # the hub the colours stay the same. A relay keeps one per group it serves.
        def _known_path(group_id: str) -> Path:
            return state_dir / f"known_devices.{re.sub(r'[^A-Za-z0-9._-]', '_', group_id)}.json"

        self._known_by_group: dict[str, KnownDevices] = {
            g.id: KnownDevices(_known_path(g.id))
            for g in (config.serve_groups if config.role == "relay" else ())
        }
        if config.role != "relay":
            self._known_by_group[config.group_id] = KnownDevices(_known_path(config.group_id))
        self._status_callbacks: list[Callable[[dict[str, Any]], None]] = []
        # What the hub last told this member: who the hub is and who is online.
        self._hub_view: dict[str, Any] | None = None
        self._status_lock = threading.Lock()

        self._cipher: GroupCipher | None = None
        if config.role != "relay" and config.e2e_key is not None:
            self._cipher = GroupCipher(config.e2e_key)

        self._dropped_undecryptable: int = 0

        self._stat_published: int = 0
        self._stat_sent: int = 0
        self._stat_received: int = 0
        self._stat_applied: int = 0
        self._stat_ignored: int = 0
        self._stat_rejected_skew: int = 0
        self._stat_rejected_invalid: int = 0
        self._state_stats_lock = threading.Lock()
        self._last_skew_warn_by_author: dict[str, float] = {}
        self._state_callbacks: list[Callable[[str, str, bytes], None]] = []
        self._clip_callbacks: list[Callable[[str, StateVersion, bytes], None]] = []

        # Delivery acks, off until the app says it will confirm what it applies.
        self._acks: bool = False
        self._hub_acks: bool = False  # the hub of the current link answered ack_sub
        self._delivery = DeliveryTracker()
        self._confirmed: dict[StateVersion, None] = {}
        self.link_keepalive: float = LINK_KEEPALIVE_S

        # Early signal (meshcore.coming), off until the app asks for it: then this node
        # subscribes, announces its own uploads once the hub said coming_ready, and passes
        # the hub's state_coming / state_dropped (and its own drops) to the callbacks.
        self._coming: bool = False
        self._hub_coming: bool = False  # the hub of the current link answered coming_sub
        self._coming_callbacks: list[Callable[[str, StateVersion, int, str | None, str], None]] = []
        self._dropped_callbacks: list[Callable[[str, StateVersion, str], None]] = []

        self._hub: HubServer | None = None
        self._election: Election | None = None
        self._link: Link | None = None
        # _desired_hub is the election result; _current_hub is the hub this node is
        # actually attached to (its own server, or a connected client link). Keeping
        # them apart means hub_id only moves once the new link is usable, so callers
        # that wait for hub_id do not publish into a half-migrated cluster.
        self._desired_hub: str | None = None
        self._current_hub: str | None = None
        self._client_roster: list[Hello] | None = None

        self._receive_callbacks: list[Callable[[str | None, bytes], None]] = []
        self._hub_changed_callbacks: list[Callable[[str], None]] = []

        # Joining with a code (docs/design/easy-setup.md): off until the app enables it.
        self._pair_enabled: bool = False
        self._pair_lock = threading.Lock()
        self._pair_local: dict[str, dict[str, Any]] = {}  # waiting on our own server
        self._pair_remote: dict[str, dict[str, Any]] = {}  # waiting on the hub we use
        self._pair_inbox: dict[str, queue.Queue[dict[str, Any]]] = {}
        self._pair_callbacks: list[Callable[[list[dict[str, Any]]], None]] = []
        self._granted_ids: set[str] = set()  # given out here, maybe not connected yet

        self._started: bool = False
        self._stopped: bool = False
        self._lifecycle_lock = threading.RLock()
        self._link_lock = threading.Lock()
        self._roster_lock = threading.Lock()

    @property
    def device_id(self) -> str:
        """Local device ID."""
        return self._config.device_id

    @property
    def group_id(self) -> str:
        """Group ID for this node."""
        return self._config.group_id

    @property
    def is_relay(self) -> bool:
        """Whether this node runs as a relay."""
        return self._config.role == "relay"

    @property
    def relay_id(self) -> str | None:
        """Device ID of the configured preferred relay hub, or None."""
        return self._config.relay.device_id if self._config.relay is not None else None

    @property
    def dropped_undecryptable(self) -> int:
        """Count of received frames dropped due to decryption failure."""
        with self._lifecycle_lock:
            return self._dropped_undecryptable

    @property
    def hub_id(self) -> str | None:
        """The hub this node is attached to, or None while (re)connecting."""
        if self.is_relay:
            return None
        with self._lifecycle_lock:
            return self._current_hub

    @property
    def is_hub(self) -> bool:
        """Whether this node is the elected hub (not just a listener)."""
        if self.is_relay:
            return False
        with self._lifecycle_lock:
            return (
                self._desired_hub == self.device_id
                and self._hub is not None
                and self._hub.running
            )

    @property
    def connected(self) -> bool:
        """Whether the node is connected to the elected hub (or serving as hub)."""
        if self.is_relay:
            return False
        if self.is_hub:
            return self._hub is not None and self._hub.running
        with self._link_lock:
            return self._link is not None and self._link.connected

    @property
    def connection_url(self) -> str | None:
        """The WebSocket URL of the active client link, or None."""
        with self._link_lock:
            if self._link is not None and self._link.connected:
                return self._link.url
            return None

    @property
    def discovery(self) -> Discovery | None:
        """The Discovery instance, or None if discovery is off or relay."""
        with self._lifecycle_lock:
            return self._discovery

    def on_receive(self, callback: Callable[[str | None, bytes], None]) -> None:
        """Register a callback for received application payloads."""
        self._receive_callbacks.append(callback)

    def on_hub_changed(self, callback: Callable[[str], None]) -> None:
        """Register a callback for elected hub changes."""
        self._hub_changed_callbacks.append(callback)

    def on_status(self, callback: Callable[[dict[str, Any]], None]) -> None:
        """Register a callback for status events: ``{"event": "roster", ...}`` and
        ``{"event": "flow", ...}`` (only flows that involve this device)."""
        self._status_callbacks.append(callback)

    def _emit_status(self, event: dict[str, Any]) -> None:
        for cb in list(self._status_callbacks):
            try:
                cb(event)
            except Exception:
                logger.debug("status callback failed", exc_info=True)

    @property
    def known_devices(self) -> KnownDevices | None:
        """The remembered devices of this node's group (``None`` on a relay)."""
        if self.is_relay:
            return None
        return self._known_by_group.get(self._config.group_id)

    def hub_info(self) -> dict[str, Any] | None:
        """Who the hub is now: ``{"id", "name", "role", "self"}``, or ``None`` with no hub."""
        if self.is_relay:
            return None
        if self.is_hub:
            return {
                "id": self.device_id,
                "name": self._config.name,
                "role": ROLE_DEVICE_HUB,
                "self": True,
            }
        hub_id = self.hub_id
        if hub_id is None:
            return None
        with self._status_lock:
            view = self._hub_view
        name = hub_id
        if view is not None and view.get("hub") is not None and view["hub"]["id"] == hub_id:
            name = view["hub"]["name"]
        role = ROLE_RELAY if hub_id == self.relay_id else ROLE_DEVICE_HUB
        return {"id": hub_id, "name": name, "role": role, "self": False}

    def status_snapshot(self) -> dict[str, Any]:
        """Hub and known devices as this node sees them now.

        As a client this is what the hub last said, with the live part (``online``) from
        that message; devices this node remembers but the hub did not list are added as
        offline. As the hub it is computed from the live connections.
        """
        known = self.known_devices
        hub = self.hub_info()
        if self.is_relay or known is None:
            return {"hub": None, "devices": []}
        if self.is_hub and self._hub is not None:
            return {"hub": hub, "devices": self._hub.status_view(self._config.group_id)["devices"]}
        with self._status_lock:
            view = self._hub_view
        online = (
            {d["id"] for d in view["devices"] if d["online"]} if view is not None else set()
        )
        devices = known.view(online)
        # The device itself is online whenever it has a hub.
        if self.connected:
            for item in devices:
                if item["id"] == self.device_id:
                    item["online"] = True
        return {"hub": hub, "devices": devices}

    def _handle_client_status(self, event: dict[str, Any]) -> None:
        """A status event from the hub: remember the roster, pass everything on."""
        if event.get("event") == "roster":
            known = self.known_devices
            if known is not None:
                known.merge(
                    {
                        "id": d["id"],
                        "name": d["name"],
                        "kind": d["kind"],
                        "color": d["color"],
                        "last_seen": d["last_seen"],
                    }
                    for d in event["devices"]
                )
            with self._status_lock:
                self._hub_view = {"hub": event.get("hub"), "devices": event["devices"]}
            # Tell our own users who the hub is as the hub itself said it.
            event = dict(event)
            hub = self.hub_info()
            if hub is not None:
                event["hub"] = {k: hub[k] for k in ("id", "name", "role")}
        self._emit_status(event)

    def start(self) -> None:
        """Start hub server listener, election, and hub connection tracking. Idempotent."""
        with self._lifecycle_lock:
            self._wanted = True
            if self._started:
                return
            if self._check_removed():
                return

            # Security gate before starting any network thread
            if self._config.role != "relay" and self._config.e2e_key is None:
                non_loopback = False
                if not _is_loopback(self._config.bind):
                    non_loopback = True
                else:
                    for peer in self._config.peers:
                        if peer.address and not _is_loopback(_extract_host(peer.address)):
                            non_loopback = True
                            break
                        for addr in peer.addresses:
                            if not _is_loopback(addr.host):
                                non_loopback = True
                                break
                        if non_loopback:
                            break
                    if not non_loopback and self._config.relay is not None:
                        if not _is_loopback(_extract_host(self._config.relay.address)):
                            non_loopback = True

                if non_loopback:
                    if not self._config.allow_insecure:
                        raise NodeError(
                            "e2e_key is required when binding to or connecting to non-loopback addresses, "
                            "unless allow_insecure=True is explicitly set"
                        )
                    logger.warning(
                        "allow_insecure=True is set: node running without e2e_key on non-loopback address"
                    )

            self._started = True
            self._stopped = False

            try:
                self._start_services()
            except BaseException:
                # Leave nothing half-started: release the hub port and let a
                # later start() try again instead of silently doing nothing.
                self._stop_services()
                raise

    def _start_services(self) -> None:
        if self._config.role == "relay":
            relay_registers = {
                g.id: StateRegister(MAX_STATE_KEYS_PER_GROUP)
                for g in self._config.serve_groups
            }
            self._hub = HubServer(
                groups=self._config.serve_groups,
                host=self._config.bind,
                port=self._config.port,
                max_frame_bytes=self._config.max_frame_bytes,
                device_id=None,
                on_data=None,
                state_registers=relay_registers,
                wall_clock=time.time,
                known_by_group=self._known_by_group,
                hub_role=ROLE_RELAY,
                status_id=self._config.device_id,
                status_name=self._config.name,
                members=self._members,
            )
            self._hub.start()
            return

        # Member role
        # 1. Start hub server listener on bind:port
        self._hub = HubServer(
            token=self._config.token,
            host=self._config.bind,
            port=self._config.port,
            max_frame_bytes=self._config.max_frame_bytes,
            device_id=self._config.device_id,
            name=self._config.name,
            perm=self._config.perm,
            temp_rank=self._config.temp_rank,
            will_hub=self._config.will_hub,
            group_id=self._config.group_id,
            on_data=self._on_hub_data,
            state_registers={self._config.group_id: self._state_register},
            wall_clock=self._wall_clock,
            on_state_stat=self._record_state_stat,
            on_state_won=self._on_hub_state_won,
            kind=self._config.kind,
            known_by_group=self._known_by_group,
            hub_role=ROLE_DEVICE_HUB,
            on_status=self._emit_status,
            local_acks=self._acks,
            on_delivery=self._handle_ack,
            on_pair=self._on_local_pair,
            members=self._members,
            first_log=self._is_our_log,
            on_coming=self._handle_coming,
        )
        self._hub.start()

        # 2. Start discovery (if enabled)
        if self._config.discovery:
            sock: DiscoverySocket | None = None
            try:
                sock = (
                    self._discovery_socket_factory()
                    if self._discovery_socket_factory is not None
                    else create_udp_socket(self._config.discovery_port)
                )
                self._discovery = Discovery(
                    group_id=self._config.group_id,
                    device_id=self._config.device_id,
                    token=self._config.token,
                    port=self._hub.port,
                    socket=sock,
                    peers={p.device_id for p in self._config.peers},
                    # Discovery timestamps cross devices, so they must be wall
                    # clock; the election clock is monotonic and stays there.
                    clock=time.time,
                    interval=self._config.discovery_interval,
                    discovery_port=self._config.discovery_port,
                    logger=logging.getLogger("meshcore.discovery"),
                )
                self._discovery.start()
            except Exception as exc:
                # Discovery is optional (a taken UDP port included): the hub still
                # works over its TCP port and the configured peer addresses.
                logger.warning("LAN discovery is off, continuing without it: %s", exc)
                self._discovery = None
                if sock is not None:
                    try:
                        sock.close()
                    except Exception:
                        pass

        # 3. Start election driver
        preferred_id = self._config.relay.device_id if self._config.relay is not None else None
        self._election = Election(
            self_hello=self._config.hello(),
            peers=self._config.peers,
            ping=self._ping,
            clock=self._clock if self._clock is not None else time.monotonic,
            heartbeat=self._config.heartbeat,
            missed_pongs=self._config.missed_pongs,
            probe_timeout=self._config.probe_timeout,
            debounce=self._config.debounce,
            preferred_id=preferred_id,
            on_hub_changed=self._handle_hub_changed,
            logger=logging.getLogger("meshcore.election"),
            alone=self._alone_on_own_hub,
        )
        self._election.start()

    def _alone_on_own_hub(self) -> bool:
        """This device is the hub and no other device of its group is attached to it."""
        hub = self._hub
        if hub is None or not self.is_hub:
            return False
        return hub.online_ids(self._config.group_id) <= {self.device_id}

    def stop(self) -> None:
        """Stop link, election, discovery, and hub server, and release listening port. Idempotent."""
        with self._lifecycle_lock:
            self._wanted = False
        self._stop_services()

    def _stop_services(self) -> None:
        with self._lifecycle_lock:
            if self._stopped or not self._started:
                self._stopped = True
                return
            self._stopped = True
            self._started = False

            election = self._election
            self._election = None

            discovery = self._discovery
            self._discovery = None

            hub = self._hub
            self._hub = None

        if election is not None:
            election.stop()

        if discovery is not None:
            discovery.stop()

        # Only after the election has stopped: until then it can still replace the
        # link or the hub id.
        with self._link_lock:
            link = self._link
            self._link = None
            self._desired_hub = None
            self._current_hub = None

        if link is not None:
            link.close()

        if hub is not None:
            hub.stop()

    def publish(self, payload: bytes | bytearray | memoryview) -> None:
        """Publish payload to the cluster. Raises NodeError if no live route or relay."""
        if self.is_relay:
            raise NodeError("Relay nodes cannot publish")
        if not isinstance(payload, (bytes, bytearray, memoryview)):
            raise NodeError(f"payload must be bytes-like, got {type(payload).__name__}")
        raw_bytes = bytes(payload)
        if self._cipher is not None:
            try:
                frame = self._cipher.encrypt(raw_bytes)
            except Exception as exc:
                raise NodeError(f"Encryption failed: {exc}") from exc
        else:
            frame = raw_bytes

        if self.is_hub:
            if self._hub is None or not self._hub.running:
                raise NodeError("Hub server is not running")
            self._hub.broadcast(frame, group_id=self._config.group_id)
        else:
            self._ensure_link()
            with self._link_lock:
                link = self._link
                if link is None or not link.connected:
                    raise NodeError("No live link to hub")
                try:
                    link.send(frame)
                except LinkError as exc:
                    raise NodeError(str(exc)) from exc

    @property
    def state_stats(self) -> StateStats:
        """Frozen snapshot of state channel counters."""
        with self._state_stats_lock:
            return StateStats(
                published=self._stat_published,
                sent=self._stat_sent,
                received=self._stat_received,
                applied=self._stat_applied,
                ignored=self._stat_ignored,
                rejected_skew=self._stat_rejected_skew,
                rejected_invalid=self._stat_rejected_invalid,
            )

    def _record_state_stat(self, name: str, count: int = 1) -> None:
        with self._state_stats_lock:
            if name == "published":
                self._stat_published += count
            elif name == "sent":
                self._stat_sent += count
            elif name == "received":
                self._stat_received += count
            elif name == "applied":
                self._stat_applied += count
            elif name == "ignored":
                self._stat_ignored += count
            elif name == "rejected_skew":
                self._stat_rejected_skew += count
            elif name == "rejected_invalid":
                self._stat_rejected_invalid += count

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

    def on_state(self, callback: Callable[[str, str, bytes], None]) -> None:
        """Register a callback (key, author, payload) for newly-applied received states."""
        self._state_callbacks.append(callback)

    def get_state(self, key: str) -> bytes | None:
        """Return the latest plaintext this node knows for key, or None."""
        if self.is_relay:
            return None
        return self._state_register.get_payload(key)

    def get_state_version(self, key: str) -> StateVersion | None:
        """Return the latest StateVersion this node knows for key, or None."""
        if self.is_relay:
            return None
        return self._state_register.get_version(key)

    def publish_state(
        self,
        key: str,
        payload: bytes | bytearray | memoryview,
        *,
        to: Iterable[str] | None = None,
        mime: str | None = None,
    ) -> None:
        """Local-first state publish with total ordering via HLC.

        ``to`` limits the receivers to those device ids (none: everyone, as before);
        ``mime`` is the content type, shown in flow events. Both travel in the clear
        header, never the content.

        Raises NodeError for relay nodes, bad keys, non-bytes payloads, or oversized values.
        """
        if self.is_relay:
            raise NodeError("Relay nodes cannot publish")
        if not is_valid_state_key(key):
            raise NodeError(f"Invalid state key: {key!r}")
        if not isinstance(payload, (bytes, bytearray, memoryview)):
            raise NodeError(f"payload must be bytes-like, got {type(payload).__name__}")

        raw_bytes = bytes(payload)
        cap = getattr(self._config, "max_state_payload_bytes", MAX_STATE_PAYLOAD_BYTES)
        if len(raw_bytes) > cap:
            raise NodeError(
                f"state value too large: {len(raw_bytes)} bytes exceeds cap {cap}"
            )

        version, corrected = self._hlc.publish()

        if self._cipher is not None:
            try:
                body = self._cipher.encrypt(raw_bytes)
            except Exception as exc:
                raise NodeError(f"Encryption failed: {exc}") from exc
        else:
            body = raw_bytes

        try:
            frame = encode_state_frame(key, version, body, to=to, mime=mime)
        except Exception as exc:
            raise NodeError(str(exc)) from exc

        if len(frame) > self._config.max_frame_bytes:
            raise NodeError(
                f"state frame too large: {len(frame)} bytes exceeds max_frame_bytes {self._config.max_frame_bytes}"
            )

        # Merge locally; on clock correction replace self-authored poisoned entry
        self._state_register.merge(key, version, raw_bytes, frame_bytes=frame, force=corrected)
        with self._state_stats_lock:
            self._stat_published += 1
        if self._acks:
            self._delivery.published(version, len(frame), frame)

        # Best-effort send:
        if self.is_hub:
            if self._hub is not None and self._hub.running:
                self._delivery.sent(version)
                sent_count = self._hub.submit_local_state(
                    key, version, body, frame, group_id=self._config.group_id
                )
                with self._state_stats_lock:
                    self._stat_sent += sent_count
        else:
            with self._link_lock:
                link = self._link
                if link is not None and link.connected:
                    self._delivery.sent(version)
                    if self._coming and self._hub_coming:
                        try:
                            # Same connection, just before the frame: the hub has it first.
                            link.send_control(
                                encode_state_coming(
                                    key, version, len(frame), mime=mime,
                                    to=list(to) if to is not None else None,
                                    phase=PHASE_SENDING,
                                )
                            )
                        except Exception:
                            pass
                    try:
                        link.send(frame)
                        with self._state_stats_lock:
                            self._stat_sent += 1
                    except Exception:
                        pass

    # -- delivery acks -----------------------------------------------------------

    def enable_acks(self) -> None:
        """Opt in: the app confirms with :meth:`ack_state` every clip it applies, and
        calls :meth:`tick_delivery` often. Own clips are then resent when unconfirmed."""
        self._acks = True
        if self._hub is not None and not self.is_relay:
            self._hub.set_local_acks(True)

    @property
    def unconfirmed(self) -> StateVersion | None:
        """The own clip still waiting for a confirmation, or ``None``."""
        return self._delivery.pending

    def cancel_delivery(self) -> None:
        """Stop resending (the app was paused)."""
        self._delivery.cancel()

    # -- early signal ------------------------------------------------------------

    def enable_coming(self) -> None:
        """Opt in to the early signal (``docs/design/incoming-status-feed.md``): from the
        next connection, subscribe to it and announce this device's own uploads."""
        if self._coming:
            return
        self._coming = True
        with self._link_lock:
            link = self._link
        if link is not None and link.connected:
            try:
                link.send_control(encode_coming_sub())
            except LinkError:
                pass

    def on_state_coming(
        self, callback: Callable[[str, StateVersion, int, str | None, str], None]
    ) -> None:
        """``callback(key, version, wire_bytes, mime, phase)`` when a value for this
        device is on its way (phase ``sending`` or ``forwarding``)."""
        self._coming_callbacks.append(callback)
        self.enable_coming()

    def on_state_dropped(self, callback: Callable[[str, StateVersion, str], None]) -> None:
        """``callback(key, version, reason)`` when an announced value will not come, or a
        frame for this device was dropped here (``superseded``, ``rejected``,
        ``undecryptable``)."""
        self._dropped_callbacks.append(callback)
        self.enable_coming()

    def _handle_coming(self, event: dict[str, Any]) -> None:
        """An early-signal event from the hub of our link, or from our own hub server."""
        kind = event.get("event")
        if kind == "ready":
            self._hub_coming = True
            return
        version = event.get("version")
        if not isinstance(version, StateVersion) or version.author == self.device_id:
            return
        if kind == "coming":
            to = event.get("to")
            if to is not None and self.device_id not in to:
                return
            for cb in list(self._coming_callbacks):
                try:
                    cb(event["key"], version, event["wire_bytes"], event["mime"], event["phase"])
                except Exception:
                    pass
        elif kind == "dropped":
            self._notify_dropped(event["key"], version, event["reason"])

    def _notify_dropped(self, key: str, version: StateVersion, reason: str) -> None:
        for cb in list(self._dropped_callbacks):
            try:
                cb(key, version, reason)
            except Exception:
                pass

    def on_clip(self, callback: Callable[[str, StateVersion, bytes], None]) -> None:
        """Like :meth:`on_state`, with the whole version (its ID, for :meth:`ack_state`)."""
        self._clip_callbacks.append(callback)

    def _notify_state(self, key: str, version: StateVersion, payload: bytes) -> None:
        for cb in list(self._state_callbacks):
            try:
                cb(key, version.author, payload)
            except Exception:
                pass
        for clip_cb in list(self._clip_callbacks):
            try:
                clip_cb(key, version, payload)
            except Exception:
                pass

    def ack_state(self, version: StateVersion) -> None:
        """Tell the author that this device applied its clip. Never raises."""
        if not self._acks or version.author == self.device_id:
            return
        self._confirmed[version] = None
        while len(self._confirmed) > MAX_STATE_KEYS_PER_GROUP:
            self._confirmed.pop(next(iter(self._confirmed)), None)
        if self.is_hub:
            if self._hub is not None:
                self._hub.local_ack(version, self._config.group_id)
            return
        with self._link_lock:
            link = self._link
        if link is not None and link.connected and self._hub_acks:
            try:
                link.send_control(encode_clip_ack(version))
            except LinkError:
                pass  # the hub repeats the clip after the reconnect, and we confirm again

    def tick_delivery(self) -> None:
        """Resend the unconfirmed own clip, or give up on a silent link, when due."""
        if not self._acks or not (self.is_hub or self._hub_acks):
            return
        # Without _link_lock: a reconnect can hold it for seconds, and the app polls its
        # clipboard on this thread.
        link = self._link
        uploading = link is not None and not self.is_hub and link.uploading
        due = self._delivery.tick(uploading)
        if due is None:
            return
        action, version, frame = due
        if self.is_hub:
            if action == RETRANSMIT and self._hub is not None:
                self._delivery.sent(version)
                self._hub.retransmit_local(frame, self._config.group_id)
            return
        if link is None or not link.connected:
            return  # the reconnect resends it
        if action == RETRANSMIT:
            logger.info("clip not confirmed yet: sending it once more")
            self._delivery.sent(version)
            try:
                link.send(frame)
            except LinkError:
                pass
        elif action == RECONNECT:
            logger.info("no answer from the hub: reconnecting")
            link.drop()

    def _handle_ack(self, event: dict[str, Any]) -> None:
        """A delivery message from the hub (or from our own hub server)."""
        if event["event"] == "ready":
            self._hub_acks = True
        elif event["event"] == "held":
            self._delivery.held(event["id"], event["waiting"])
        elif event["event"] == "ack":
            self._delivery.acked(event["id"], event["from"])

    # -- joining with a code ----------------------------------------------------------

    def enable_pairing(self) -> None:
        """Hear about devices waiting to join (on our own server and on the hub we use),
        and take part in the group's signed device list."""
        self._pair_enabled = True
        self._enable_members()
        with self._link_lock:
            link = self._link
        if link is not None and link.connected:
            try:
                link.send_control(_PAIR_SUB)
                self._subscribe_list(link)
            except LinkError:
                pass

    def on_pair_waiting(self, callback: Callable[[list[dict[str, Any]]], None]) -> None:
        """Call ``callback(requests)`` whenever the list of waiting devices changes."""
        self._pair_callbacks.append(callback)

    def pair_requests(self) -> list[dict[str, Any]]:
        """Devices waiting to join: ``{"room", "alg", "pk", "info", "via"}``."""
        with self._pair_lock:
            out = [dict(r, via="self") for r in self._pair_local.values()]
            out += [
                dict(r, via="hub") for k, r in self._pair_remote.items() if k not in self._pair_local
            ]
        return out

    def _on_pair_event(self, event: Any, local: bool) -> None:
        if not isinstance(event, dict):
            return
        kind = event.get("type")
        if kind == CONTROL_PAIR_WAITING:
            requests = event.get("requests")
            if not isinstance(requests, list):
                return
            table = {
                r["room"]: r for r in requests[:16]
                if isinstance(r, dict) and isinstance(r.get("room"), str)
            }
            with self._pair_lock:
                if local:
                    self._pair_local = table
                else:
                    self._pair_remote = table
            current = self.pair_requests()
            for cb in list(self._pair_callbacks):
                try:
                    cb(current)
                except Exception:
                    logger.debug("pair callback failed", exc_info=True)
        elif kind == CONTROL_PAIR_MSG:
            room, msg = event.get("room"), event.get("msg")
            with self._pair_lock:
                inbox = self._pair_inbox.get(room) if isinstance(room, str) else None
            if inbox is not None and isinstance(msg, dict):
                inbox.put(msg)

    def _on_local_pair(self, event: dict[str, Any]) -> None:
        if event.get("type") == CONTROL_GROUP_HELLO:
            self._on_list_event(event)
        else:
            self._on_pair_event(event, local=True)

    def _on_remote_pair(self, event: dict[str, Any]) -> None:
        if event.get("type") in (CONTROL_GROUP_HEAD, CONTROL_GROUP_LOG, CONTROL_GROUP_HELLO):
            self._on_list_event(event)
        else:
            self._on_pair_event(event, local=False)

    def _pair_send(self, room: str, msg: dict[str, Any], local: bool) -> None:
        if local:
            if self._hub is None:
                raise PairingError("this device's server is not running")
            self._hub.pair_send_local(room, msg)
            return
        with self._link_lock:
            link = self._link
        if link is None or not link.connected:
            raise PairingError("not connected to the hub")
        text = json.dumps({"type": CONTROL_PAIR_SEND, "room": room, "msg": msg}, separators=(",", ":"))
        try:
            link.send_control(text)
        except LinkError as exc:
            raise PairingError("not connected to the hub") from exc

    def grant_for(self, record: dict[str, Any], device_id: str) -> dict[str, Any]:
        """What a new device needs to run in this group. Holds the group secrets."""
        cfg = self._config
        peers: list[dict[str, Any]] = []
        for p in cfg.peers:
            if p.device_id == device_id:
                continue
            peers.append({
                "device_id": p.device_id, "name": p.name, "address": p.address,
                "addresses": [
                    {"kind": a.kind, "host": a.host, **({"port": a.port} if a.port else {})}
                    for a in p.addresses
                ],
                "will_hub": p.will_hub,
            })
        if cfg.will_hub and not _is_loopback(cfg.bind) and cfg.bind not in ("0.0.0.0", "::"):
            host = f"[{cfg.bind}]" if ":" in cfg.bind else cfg.bind
            peers.append({
                "device_id": cfg.device_id, "name": cfg.name, "address": f"{host}:{cfg.port}",
                "addresses": [], "will_hub": True,
            })
        grant: dict[str, Any] = {
            "v": 1,
            "group": cfg.group_id,
            "token": cfg.token,
            "device_id": device_id,
            "peers": peers,
            "relay": (
                {"address": cfg.relay.address, "device_id": cfg.relay.device_id}
                if cfg.relay is not None else None
            ),
            "by": cfg.device_id,
            "log": self._log.entries,
        }
        # A relay passes clips along unread: it never gets the key (docs/design/easy-setup.md).
        if record.get("role") != "relay" and cfg.e2e_key is not None:
            grant["e2e_key"] = cfg.e2e_key
        return grant

    def _taken_ids(self) -> set[str]:
        taken = {self.device_id} | {p.device_id for p in self._config.peers}
        if self._config.relay is not None:
            taken.add(self._config.relay.device_id)
        known = self.known_devices
        if known is not None:
            taken |= {d.id for d in known.entries()}
        return taken | self._granted_ids | set(self._log.devices)

    def approve_join(self, room: str, code: str, *, timeout: float = 30.0) -> dict[str, Any]:
        """Let the device waiting in ``room`` in, if ``code`` is its code.

        Returns its record (with the id it was given). Raises
        :class:`meshcore.pairing.PairingError` (``WrongCode`` for a wrong code).
        """
        if self.is_relay:
            raise PairingError("a relay cannot approve: approve on a device of the group")
        with self._pair_lock:
            local = room in self._pair_local
            request = self._pair_local.get(room) or self._pair_remote.get(room)
            if request is None:
                raise PairingError("that device is not waiting any more")
            if room in self._pair_inbox:
                raise PairingError("that device is being approved already")
            inbox: queue.Queue[dict[str, Any]] = queue.Queue()
            self._pair_inbox[room] = inbox
        try:
            approver = Approver(request, code)

            def answer(wait: float) -> dict[str, Any]:
                try:
                    return inbox.get(timeout=wait)
                except queue.Empty:
                    raise PairingError("the new device did not answer") from None

            self._pair_send(room, approver.accept_message(), local)
            approver.on_confirm(answer(timeout))
            device_id = approver.record["id"]
            taken = self._taken_ids()
            before = self._log.last_id_of(approver.record["sign"])
            if before is not None:  # the same device again: it keeps its id
                device_id = before
                taken.discard(before)
            n = 2
            while device_id in taken:
                device_id = f"{approver.record['id'][:56]}-{n}"
                n += 1
            self._granted_ids.add(device_id)
            record = dict(approver.record, id=device_id)
            # Into the device list first, so that the list in the grant has it.
            if record["role"] == ROLE_DEVICE and self._identity is not None:
                try:
                    self._add_to_list(record)
                except PairingError as exc:
                    if self._log.removal_of(record["sign"]) is not None:
                        raise  # it would read that it is removed, and stop
                    # Not lost: it asks to be listed itself once it is connected.
                    logger.info("device %s is not in the device list yet: %s", device_id, exc)
            grant = self.grant_for(approver.record, device_id)
            # Where the request was: on this device's own server (then the new device has
            # just reached this device at that address) or on the hub it uses.
            grant["via"] = "self" if local else "hub"
            self._pair_send(room, approver.grant_message(grant), local)
            approver.on_done(answer(10.0))
            logger.info("device %s (%s) joined the group", device_id, record["kind"])
            return record
        finally:
            with self._pair_lock:
                self._pair_inbox.pop(room, None)

    def roster(self) -> list[Hello]:
        """Return the current cluster roster sorted by coordination.order."""
        if self.is_relay:
            return []
        if self.is_hub:
            if self._hub is not None and self._hub.running:
                return self._hub.roster(self._config.group_id)
        with self._roster_lock:
            if self._client_roster is not None:
                filtered = [h for h in self._client_roster if h.group_id == self._config.group_id]
                return order(filtered)
        return [self._config.hello()]

    def _ping(self, target_id: str, timeout: float) -> bool:
        if target_id == self.device_id:
            return True

        if not self._can_reach(self.device_id, target_id):
            return False

        # The hub we are attached to is asked on that connection. Only when it does not
        # answer there is a new one opened, like for every other device (B58).
        with self._link_lock:
            attached = self._check_link and target_id == self._current_hub
            link = self._link if attached else None
        if link is not None and link.alive(timeout):
            return True

        if self._config.relay is not None and target_id == self._config.relay.device_id:
            try:
                url = format_ws_url(self._config.relay.address)
            except ValueError:
                return False
            if not self._probe_url(url, timeout):
                return False
            # The first connect can fail although the probe got through, and nothing else
            # tries again while the elected hub stays the same (B62). A link that exists
            # reconnects by itself.
            if target_id == self._desired_hub:
                with self._link_lock:
                    missing = self._link is None
                if missing:
                    self._ensure_link(target_id)
            return True

        peer = self._peer_by_id.get(target_id)
        if peer is None:
            return False

        discovered = (
            self._discovery.addresses_for(target_id)
            if self._discovery is not None
            else ()
        )
        last_good = self._last_good.get(target_id)
        candidates = ordered_addresses(peer, discovered=discovered, last_good=last_good)
        if not candidates:
            return False

        clock_fn = self._clock if self._clock is not None else time.monotonic
        start_time = clock_fn()

        for addr in candidates:
            elapsed = clock_fn() - start_time
            remaining = timeout - elapsed
            if remaining <= 0:
                break
            per_addr_timeout = min(self._config.address_timeout, remaining)
            url = addr.websocket_url
            if self._probe_url(url, per_addr_timeout):
                self._last_good.set(target_id, addr)
                if target_id == self._desired_hub and target_id != self.device_id:
                    self._ensure_link(target_id)
                return True

        return False

    def _handle_hub_changed(self, new_hub: str) -> None:
        old_hub = self._current_hub
        forced = self._election is not None and self._election.last_forced
        reason = "forced: no reachable device will_hub" if forced else "election probe"
        logger.info("Hub changed from %s to %s (%s)", old_hub, new_hub, reason)

        if new_hub == self.device_id:
            with self._link_lock:
                if self._link is not None:
                    self._link.close()
                    self._link = None
            # Publish the new role only after _current_hub is consistent: is_hub
            # keys off _desired_hub, so a stale hub_id here would be a visible
            # window in which is_hub is True while hub_id still names the old hub.
            self._current_hub = new_hub
            self._desired_hub = new_hub
            if self._hub is not None:
                self._hub.observe_self()
        else:
            self._desired_hub = new_hub
            self._ensure_link(new_hub)
            # Whoever is still connected to our own server is served by nobody now.
            if self._hub is not None:
                self._hub.drop_clients()

        # Notify callbacks outside internal locks
        for cb in list(self._hub_changed_callbacks):
            try:
                cb(new_hub)
            except Exception:
                pass

    def _ensure_link(self, target_hub: str | None = None) -> None:
        hub = target_hub if target_hub is not None else self._desired_hub
        if hub is None or hub == self.device_id:
            return

        if self._config.relay is not None and hub == self._config.relay.device_id:
            try:
                candidates = [parse_address(self._config.relay.address)]
            except ValueError:
                return
        else:
            peer = self._peer_by_id.get(hub)
            if peer is None:
                return
            discovered = (
                self._discovery.addresses_for(hub)
                if self._discovery is not None
                else ()
            )
            last_good = self._last_good.get(hub)
            candidates = ordered_addresses(peer, discovered=discovered, last_good=last_good)

        if not candidates:
            return

        candidate_urls = [c.websocket_url for c in candidates]

        with self._link_lock:
            # An election cycle can still be running while stop() waits for it;
            # it must not give a stopped node a new link.
            if self._stopped:
                return

            if self._link is not None:
                if self._link.url in candidate_urls and self._link.connected:
                    matching_addr = next(
                        c for c in candidates if c.websocket_url == self._link.url
                    )
                    self._last_good.set(hub, matching_addr)
                    self._current_hub = hub
                    return
                self._link.close()
                self._link = None
                self._current_hub = None

            if not self._can_reach(self.device_id, hub):
                return

            clock_fn = self._clock if self._clock is not None else time.monotonic
            start_time = clock_fn()
            total_budget = self._config.connect_timeout

            for addr in candidates:
                elapsed = clock_fn() - start_time
                remaining = total_budget - elapsed
                if remaining <= 0:
                    break
                per_addr_timeout = min(self._config.address_timeout, remaining)
                target_url = addr.websocket_url

                link = Link(
                    url=target_url,
                    token=self._config.token,
                    hello=self._config.hello(),
                    max_frame_bytes=self._config.max_frame_bytes,
                    reconnect=True,
                    reconnect_delay=self._config.reconnect_delay,
                    connect_timeout=per_addr_timeout,
                    thread_name=f"meshcore-link-{self.device_id}",
                    on_roster=self._handle_client_roster,
                    on_payload=self._handle_client_payload,
                    on_status=self._handle_client_status,
                    on_ack=self._handle_ack,
                    keepalive=self.link_keepalive,
                    on_pair=self._on_remote_pair,
                    on_refused=lambda url=target_url: self._refused(url),
                    on_coming=self._handle_coming,
                )
                # The callback runs on the link worker thread *inside* connect(),
                # while Node still holds _link_lock, so it must be given the link
                # directly and must not take that lock (deadlock otherwise).
                link.set_on_connected(lambda: self._on_link_connected(link))
                try:
                    link.connect()
                    self._link = link
                    self._current_hub = hub
                    self._last_good.set(hub, addr)
                    return
                except LinkError:
                    link.close()

            self._link = None
            self._current_hub = None

    def _handle_client_roster(self, new_roster: list[Hello]) -> None:
        with self._roster_lock:
            self._client_roster = list(new_roster)
        if self._election is not None:
            merged: dict[str, Any] = dict(self._peer_by_id)
            for hello in new_roster:
                if hello.device_id != self.device_id:
                    merged[hello.device_id] = hello
            merged.pop(self.device_id, None)
            if self._config.relay is not None:
                merged.pop(self._config.relay.device_id, None)
            self._election.set_devices(merged.values())

    def _on_link_connected(self, link: Link) -> None:
        if not link.connected:
            return

        self._hub_acks = False
        self._hub_coming = False
        self._delivery.connected()
        try:
            # Before state_sync, so the answer comes before the hub's stored clip does.
            if self._acks:
                link.send_control(encode_ack_sub())
            if self._coming:
                link.send_control(encode_coming_sub())
            link.send_control(encode_state_sync())
        except Exception:
            return
        if self._pair_enabled:
            try:
                link.send_control(_PAIR_SUB)
                self._subscribe_list(link)
            except Exception:
                pass
        with self._pair_lock:
            self._pair_remote = {}  # a new hub: what the old one listed is gone
        # Opt in to the status feed, with the roster we remember (an old hub ignores this).
        known = self.known_devices
        try:
            link.send_control(encode_status_sub(known.to_json() if known is not None else None))
        except Exception:
            pass

        for key, entry in self._state_register.items():
            # A hub accepts a clip only from its author. Uploading what others copied
            # (a photo, say) was thrown away there, and held up our own next clip (B63).
            if entry.version.author != self.device_id:
                continue
            if entry.frame_bytes is not None:
                frame = entry.frame_bytes
            else:
                if self._cipher is not None:
                    body = self._cipher.encrypt(entry.payload)
                else:
                    body = entry.payload
                try:
                    frame = encode_state_frame(key, entry.version, body)
                except Exception:
                    continue
            self._delivery.sent(entry.version)
            try:
                link.send(frame)
                with self._state_stats_lock:
                    self._stat_sent += 1
            except Exception:
                pass

    def _handle_client_payload(self, sender_id: str | None, payload: bytes) -> None:
        if payload.startswith(STATE_MAGIC):
            with self._state_stats_lock:
                self._stat_received += 1
            try:
                parsed = decode_state_frame_ex(payload)
            except ValueError:
                with self._state_stats_lock:
                    self._stat_rejected_invalid += 1
                return
            key, version, body = parsed.key, parsed.version, parsed.body

            now_ms = int(self._wall_clock() * 1000)
            if version.wall_ms > now_ms + MAX_CLOCK_AHEAD_S * 1000:
                with self._state_stats_lock:
                    self._stat_rejected_skew += 1
                self._log_skew_warning(key, version.author, version.wall_ms, now_ms)
                self._notify_dropped(key, version, "rejected")
                return

            # Not addressed to us: a hub that predates "to" sent it to everyone. Drop it.
            if not parsed.addressed_to(self.device_id):
                with self._state_stats_lock:
                    self._stat_ignored += 1
                return

            if self._cipher is not None:
                try:
                    decrypted = self._cipher.decrypt(body)
                except Exception:
                    with self._lifecycle_lock:
                        self._dropped_undecryptable += 1
                    self._notify_dropped(key, version, "undecryptable")
                    return
            else:
                decrypted = body

            self._hlc.accept(version.wall_ms, version.counter)
            held = self._state_register.get_version(key)
            won = self._state_register.merge(key, version, decrypted, frame_bytes=payload)
            if won:
                with self._state_stats_lock:
                    self._stat_applied += 1
                self._delivery.superseded(version)
                self._notify_state(key, version, decrypted)
            else:
                with self._state_stats_lock:
                    self._stat_ignored += 1
                if held is not None and held > version:
                    # A newer value is already here: last writer wins, this one is not used.
                    self._notify_dropped(key, version, "superseded")
                if version in self._confirmed:
                    self.ack_state(version)  # sent again: our confirmation was lost
            return

        if self._cipher is not None:
            try:
                decrypted = self._cipher.decrypt(payload)
            except MeshCryptoError:
                with self._lifecycle_lock:
                    self._dropped_undecryptable += 1
                return
            except Exception:
                with self._lifecycle_lock:
                    self._dropped_undecryptable += 1
                return
        else:
            decrypted = payload

        for cb in list(self._receive_callbacks):
            try:
                cb(sender_id, decrypted)
            except Exception:
                pass

    def _on_hub_state_won(
        self, key: str, version: StateVersion, body: bytes, frame: bytes
    ) -> None:
        if self._cipher is not None:
            try:
                decrypted = self._cipher.decrypt(body)
            except Exception:
                with self._lifecycle_lock:
                    self._dropped_undecryptable += 1
                self._notify_dropped(key, version, "undecryptable")
                return
        else:
            decrypted = body

        self._state_register.force_set(
            key, StateEntry(version, decrypted, frame_bytes=frame)
        )
        self._hlc.accept(version.wall_ms, version.counter)
        # The hub keeps every clip it forwards, but this device applies only the ones
        # addressed to it ("to"); the others are not for its clipboard.
        try:
            addressed = decode_state_frame_ex(frame).addressed_to(self.device_id)
        except ValueError:
            addressed = True
        if not addressed:
            with self._state_stats_lock:
                self._stat_ignored += 1
            return
        with self._state_stats_lock:
            self._stat_applied += 1

        self._delivery.superseded(version)
        self._notify_state(key, version, decrypted)

    def _on_hub_data(self, sender_id: str | None, payload: bytes) -> None:
        if sender_id == self.device_id:
            return

        if self._cipher is not None:
            try:
                decrypted = self._cipher.decrypt(payload)
            except MeshCryptoError:
                with self._lifecycle_lock:
                    self._dropped_undecryptable += 1
                return
            except Exception:
                with self._lifecycle_lock:
                    self._dropped_undecryptable += 1
                return
        else:
            decrypted = payload

        for cb in list(self._receive_callbacks):
            try:
                cb(sender_id, decrypted)
            except Exception:
                pass
