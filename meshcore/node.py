"""Node facade tying hub server, election, and link transport together."""

from __future__ import annotations

import ipaddress
import logging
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
    encode_item_ack,
)
from meshcore.discovery import (
    Discovery,
    DiscoverySocket,
    create_udp_socket,
)
from meshcore.election import Election
from meshcore.hub import HubServer
from meshcore.link import Link, LinkError, probe_hub
from meshcore.messages import (
    CHANNEL_EVENT,
    Hello,
    STATE_MAGIC,
    decode_state_frame_ex,
    encode_state_frame,
    encode_state_sync,
    with_header,
)
from meshcore.peers import PeerLinks
from meshcore.route import ROUTE_AUTO, Plan, plan_route
from meshcore.status import (
    ROLE_DEVICE_HUB,
    ROLE_RELAY,
    KnownDevices,
    encode_status_sub,
)

__all__ = ["Node", "NodeError"]

logger = logging.getLogger("meshcore.node")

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


class Node:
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
            else (lambda url, timeout: probe_hub(url, config.token, timeout))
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
        # Event channel (plan Part 1a): callbacks (channel, author, payload); IDs already
        # given to the app (a hub may send one twice after a reconnect); own events not
        # yet handed to a hub (monotonic expiry, ID, frame).
        self._event_callbacks: list[Callable[[str, str, bytes], None]] = []
        self._events_seen: dict[StateVersion, None] = {}
        self._events_pending: list[tuple[float, StateVersion, bytes]] = []
        self._events_lock = threading.Lock()

        # Delivery acks, off until the app says it will confirm what it applies.
        self._acks: bool = False
        self._hub_acks: bool = False  # the hub of the current link answered ack_sub
        self._hub_ack_version: int = 1  # the version that hub agreed in ack_ready
        self._delivery = DeliveryTracker()
        # Direct or hub (plan Part 1b-d): the rule's settings and the peer links.
        self._route = config.route_settings()
        self._peers: PeerLinks | None = None
        self._confirmed: dict[StateVersion, None] = {}
        self.link_keepalive: float = LINK_KEEPALIVE_S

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
            if self._started:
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
                self.stop()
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

        peers, self._peers = self._peers, None
        if peers is not None:
            peers.close()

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

        # Direct or hub (plan Part 1b-d): the hub copy names who gets it straight.
        plan = self._plan_direct(to, len(frame))
        if plan is not None:
            direct_frame = frame
            frame = with_header(frame, direct=plan.direct)

        # Merge locally; on clock correction replace self-authored poisoned entry
        self._state_register.merge(key, version, raw_bytes, frame_bytes=frame, force=corrected)
        with self._state_stats_lock:
            self._stat_published += 1
        if self._acks:
            self._delivery.published(version, len(frame), frame)

        if plan is not None:
            self._start_direct(key, version, raw_bytes, direct_frame, frame, plan)
            return
        self._send_hub_copy(version, body, frame)

    def _send_hub_copy(self, version: StateVersion, body: bytes, frame: bytes) -> None:
        """Best-effort send of a state frame to the hub (or, as the hub, to everyone)."""
        key = decode_state_frame_ex(frame).key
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
                    try:
                        link.send(frame)
                        with self._state_stats_lock:
                            self._stat_sent += 1
                    except Exception:
                        pass

    # -- direct or hub (plan Part 1b-d) ---------------------------------------------

    def _peer_addresses(self, device_id: str) -> list[Any]:
        peer = self._peer_by_id.get(device_id)
        discovered = (
            self._discovery.addresses_for(device_id) if self._discovery is not None else ()
        )
        if peer is None:
            return [a for a in discovered]
        return ordered_addresses(peer, discovered=discovered, last_good=self._last_good.get(device_id))

    @property
    def peer_links(self) -> PeerLinks | None:
        return self._peers

    def _plan_direct(self, to: Iterable[str] | None, nbytes: int) -> Plan | None:
        """The plan for one item, or ``None`` when everything goes through the hub."""
        settings = self._route
        if settings.mode != ROUTE_AUTO or self.is_relay or self.is_hub or self._stopped:
            return None
        # The hub must keep the record without forwarding the item a second time: only
        # a hub that speaks ack version 2 (this version) reads the "direct" field.
        if not (self._hub_acks and self._hub_ack_version >= 2):
            return None
        roster = {h.device_id: h for h in self.roster()}
        relay_id = self._config.relay.device_id if self._config.relay is not None else None
        if to is not None:
            receivers = [d for d in to if d != self.device_id]
        else:
            receivers = [d for d in roster if d not in (self.device_id, relay_id)]
        if not receivers:
            return None
        if self._peers is None:
            self._peers = PeerLinks(
                token=self._config.token,
                hello=self._config.hello,
                addresses=self._peer_addresses,
                max_frame_bytes=self._config.max_frame_bytes,
                keepalive=self.link_keepalive,
            )
        peers = self._peers
        reach = {
            d: (peers.reach(d) if d in roster and roster[d].direct else None) for d in receivers
        }
        plan = plan_route(
            receivers, reach, nbytes, settings,
            open_links=peers.open_ids(), hub_id=self._current_hub,
        )
        logger.debug("route for %d bytes: direct %s, hub %s (%s)",
                     nbytes, plan.direct, plan.hub, plan.reason)
        return plan if plan.direct else None

    def _start_direct(
        self, key: str, version: StateVersion, raw_bytes: bytes, frame: bytes,
        hub_frame: bytes, plan: Plan,
    ) -> None:
        """Send straight to ``plan.direct`` off this thread; the hub copy goes at once when
        others need it, else when the direct sends are done; a failure tops it up."""
        assert self._peers is not None
        direct = list(plan.direct)
        state = {"failed": set(), "done": set(), "hub_sent": False, "frame": hub_frame}
        lock = threading.Lock()
        body = decode_state_frame_ex(frame).body

        def send_hub(direct_now: list[str]) -> None:
            new_frame = with_header(frame, direct=direct_now)
            entry = self._state_register.get(key)
            if entry is not None and entry.version == version:
                self._state_register.force_set(
                    key, StateEntry(version, raw_bytes, frame_bytes=new_frame)
                )
            self._delivery.replace_item(version, new_frame)
            self._send_hub_copy(version, body, new_frame)

        def on_result(result: Any) -> None:
            with lock:
                state["done"].add(result.device_id)
                if not result.ok:
                    state["failed"].add(result.device_id)
                finished = state["done"] >= set(direct)
                failed = set(state["failed"])
                # A failure: the hub copy goes at once (or again, shorter, as a top-up),
                # without the devices that failed in "direct" (B69). All done and no hub
                # copy yet: send it now. Claimed here, so each goes only once.
                send_now = (not result.ok) or (finished and not state["hub_sent"])
                state["hub_sent"] = state["hub_sent"] or send_now
            self._emit_status({
                "event": "direct", "v": 1, "to": result.device_id, "ok": result.ok,
                "why": result.reason, "net": result.net, "item": [version.wall_ms,
                version.counter, version.author], "seconds": round(result.seconds, 3),
            })
            if send_now:
                send_hub([d for d in direct if d not in failed])

        if plan.hub:
            state["hub_sent"] = True
            send_hub(direct)
        frames = {d: with_header(frame, to=[d], direct=None) for d in direct}
        self._peers.send_many(frames, version, on_result)

    # -- channels (coordination-v2 section 2, plan Part 1a) -------------------------

    def state_channel(self, name: str) -> Any:
        """A state channel: the latest value wins and every device converges on it."""
        from meshcore.channels import StateChannel

        return StateChannel(self, name)

    def event_channel(self, name: str, ttl: int = 600) -> Any:
        """An event channel: each event reaches each device once, waits at the hub for a
        device that is offline, and is dropped after ``ttl`` seconds."""
        from meshcore.channels import EventChannel

        return EventChannel(self, name, ttl)

    def on_event(self, callback: Callable[[str, str, bytes], None]) -> None:
        """Register a callback (channel, author, payload) for each new event."""
        self._event_callbacks.append(callback)

    def publish_event(
        self,
        channel: str,
        payload: bytes | bytearray | memoryview,
        *,
        ttl: int = 600,
        to: Iterable[str] | None = None,
        mime: str | None = None,
    ) -> StateVersion:
        """Send one event and return its ID. It is never stored as a value. Without a hub
        right now it waits here (until ``ttl``) and goes out on the next connection."""
        if self.is_relay:
            raise NodeError("Relay nodes cannot publish")
        if not is_valid_state_key(channel):
            raise NodeError(f"Invalid channel name: {channel!r}")
        if not isinstance(payload, (bytes, bytearray, memoryview)):
            raise NodeError(f"payload must be bytes-like, got {type(payload).__name__}")
        raw_bytes = bytes(payload)
        cap = getattr(self._config, "max_state_payload_bytes", MAX_STATE_PAYLOAD_BYTES)
        if len(raw_bytes) > cap:
            raise NodeError(f"event too large: {len(raw_bytes)} bytes exceeds cap {cap}")
        version, _ = self._hlc.publish()
        body = self._cipher.encrypt(raw_bytes) if self._cipher is not None else raw_bytes
        try:
            frame = encode_state_frame(
                channel, version, body, to=to, mime=mime, channel=CHANNEL_EVENT, ttl=ttl
            )
        except ValueError as exc:
            raise NodeError(str(exc)) from exc
        if len(frame) > self._config.max_frame_bytes:
            raise NodeError(f"event frame too large: {len(frame)} bytes")
        with self._state_stats_lock:
            self._stat_published += 1
        if self.is_hub and self._hub is not None and self._hub.running:
            reached = self._hub.submit_local_state(
                channel, version, body, frame, group_id=self._config.group_id
            )
            if reached:
                return version
            # Alone on its own hub (the relay is away, say): keep it for the next link.
        else:
            link = self._link
            if link is not None and link.connected:
                try:
                    link.send(frame)
                    with self._state_stats_lock:
                        self._stat_sent += 1
                    return version
                except Exception:
                    pass
        with self._events_lock:
            self._events_pending.append((time.monotonic() + ttl, version, frame))
            del self._events_pending[:-64]
        return version

    def _send_pending_events(self, link: Link) -> None:
        now = time.monotonic()
        with self._events_lock:
            pending = [e for e in self._events_pending if e[0] > now]
            self._events_pending = []
        for i, (_, _, frame) in enumerate(pending):
            try:
                link.send(frame)
            except Exception:
                with self._events_lock:
                    self._events_pending = pending[i:] + self._events_pending
                return

    def _apply_event(self, key: str, version: StateVersion, decrypted: bytes) -> None:
        with self._events_lock:
            if version in self._events_seen:
                return
            self._events_seen[version] = None
            while len(self._events_seen) > 1024:
                self._events_seen.pop(next(iter(self._events_seen)))
        with self._state_stats_lock:
            self._stat_applied += 1
        for cb in list(self._event_callbacks):
            try:
                cb(key, version.author, decrypted)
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

    def on_item(self, callback: Callable[[str, StateVersion, bytes], None]) -> None:
        """Like :meth:`on_state`, with the whole version (its ID, for :meth:`ack_state`)."""
        self._clip_callbacks.append(callback)

    on_clip = on_item  # the name before the library cut (plan Part 1a)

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
        if self._hub is not None:
            # It may have come straight from its author to our own server (plan Part
            # 1b-d); the server tells the author there. Nothing happens if it did not.
            self._hub.local_ack(version, self._config.group_id)
        with self._link_lock:
            link = self._link
        if link is not None and link.connected and self._hub_acks:
            try:
                link.send_control(encode_item_ack(version, v=self._hub_ack_version))
            except LinkError:
                pass  # the hub repeats the clip after the reconnect, and we confirm again

    def tick_delivery(self) -> None:
        """Resend the unconfirmed own clip, or give up on a silent link, when due."""
        peers = self._peers
        if peers is not None:
            peers.close_idle(keep=[h.device_id for h in self.roster()])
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
            self._hub_ack_version = event["v"]
            self._hub_acks = True
        elif event["event"] == "held":
            self._delivery.held(event["id"], event["waiting"])
        elif event["event"] == "ack":
            self._delivery.acked(event["id"], event["from"])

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
        self._hub_ack_version = 1
        self._delivery.connected()
        try:
            # Before state_sync, so the answer comes before the hub's stored clip does.
            if self._acks:
                link.send_control(encode_ack_sub())
            link.send_control(encode_state_sync())
        except Exception:
            return
        self._send_pending_events(link)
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
                return

            # Not addressed to us: a hub that predates "to" sent it to everyone. Drop it.
            if not parsed.addressed_to(self.device_id):
                with self._state_stats_lock:
                    self._stat_ignored += 1
                return

            if self._cipher is not None:
                try:
                    decrypted = self._cipher.decrypt(body)
                except MeshCryptoError:
                    with self._lifecycle_lock:
                        self._dropped_undecryptable += 1
                    return
                except Exception:
                    with self._lifecycle_lock:
                        self._dropped_undecryptable += 1
                    return
            else:
                decrypted = body

            self._hlc.accept(version.wall_ms, version.counter)
            if parsed.is_event:
                self._apply_event(key, version, decrypted)
                return
            won = self._state_register.merge(key, version, decrypted, frame_bytes=payload)
            if won:
                with self._state_stats_lock:
                    self._stat_applied += 1
                self._delivery.superseded(version)
                self._notify_state(key, version, decrypted)
            else:
                with self._state_stats_lock:
                    self._stat_ignored += 1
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
            except MeshCryptoError:
                with self._lifecycle_lock:
                    self._dropped_undecryptable += 1
                return
            except Exception:
                with self._lifecycle_lock:
                    self._dropped_undecryptable += 1
                return
        else:
            decrypted = body

        try:
            parsed_own = decode_state_frame_ex(frame)
        except ValueError:
            parsed_own = None
        if parsed_own is not None and parsed_own.is_event:
            self._hlc.accept(version.wall_ms, version.counter)
            if version.author != self.device_id and parsed_own.addressed_to(self.device_id):
                self._apply_event(key, version, decrypted)
            return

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
