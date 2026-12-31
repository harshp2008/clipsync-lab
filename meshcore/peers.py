"""Direct peer links (plan Part 1b-d): send an item straight to a device's own server.

Every member already runs a :class:`meshcore.hub.HubServer` on its port (for elections).
A direct send connects to that server like a member does, says ``ack_sub`` (version 2),
and sends the item addressed to that device only. The receiving server answers ``held``
once it has the whole frame; that is the success signal (a device whose rules drop the
item, or that is paused, never confirms it, but it did receive it). No ``state_sync`` is
sent on a peer link, so the peer never sends its own stored items back.

A failure (no address answers, the link drops before ``held``, or nothing within the
deadline) marks the device unreachable for a while (B69: two devices on one access-point
radio may not reach each other) and the caller falls back to the hub at once.

Pure Python and stdlib plus meshcore; it never imports clipsync.
"""

from __future__ import annotations

import dataclasses
import logging
import threading
import time
from typing import Any, Callable, Iterable

from meshcore.addressing import Address
from meshcore.coordination import StateVersion
from meshcore.delivery import encode_ack_sub
from meshcore.link import Link, LinkError
from meshcore.messages import Hello
from meshcore.route import NET_LAN, NET_TAILNET, network_of_host

__all__ = ["PeerLinks", "SendResult"]

logger = logging.getLogger("meshcore.peers")

# Per address: a LAN peer answers in milliseconds; a tailnet one may need a handshake.
CONNECT_TIMEOUT_S = {NET_LAN: 1.5, NET_TAILNET: 4.0}
# A device that failed is not tried again directly for this long (it gets the hub).
FAILED_FOR_S = 60.0
# A link nobody used for this long is closed.
IDLE_CLOSE_S = 120.0
# Deadline of one direct send: a base plus the frame at a slow rate (4G uplink, shared).
DEADLINE_BASE_S = 3.0
DEADLINE_BYTES_PER_S = 400_000


def deadline_for(nbytes: int) -> float:
    return DEADLINE_BASE_S + nbytes / DEADLINE_BYTES_PER_S


@dataclasses.dataclass
class SendResult:
    device_id: str
    ok: bool
    reason: str
    net: str | None = None
    seconds: float = 0.0


class _Peer:
    def __init__(self) -> None:
        self.link: Link | None = None
        self.net: str | None = None
        self.failed_until = 0.0
        self.last_used = 0.0
        self.held: dict[StateVersion, None] = {}
        self.cond = threading.Condition()
        self.lock = threading.Lock()  # one connect or send at a time per peer


class PeerLinks:
    """The direct links of one device, at most one per peer, opened on demand."""

    def __init__(
        self,
        *,
        token: str,
        hello: Callable[[], Hello],
        addresses: Callable[[str], list[Address]],
        max_frame_bytes: int,
        keepalive: float | None = 20.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._token = token
        self._hello = hello
        self._addresses = addresses
        self._max_frame_bytes = max_frame_bytes
        self._keepalive = keepalive
        self._clock = clock
        self._peers: dict[str, _Peer] = {}
        self._lock = threading.Lock()
        self._closed = False

    def _peer(self, device_id: str) -> _Peer:
        with self._lock:
            peer = self._peers.get(device_id)
            if peer is None:
                peer = self._peers[device_id] = _Peer()
            return peer

    # -- what the rule needs ---------------------------------------------------------

    def candidates(self, device_id: str) -> list[Address]:
        """The device's addresses, LAN ones first (a direct LAN hop beats the tailnet)."""
        try:
            found = list(self._addresses(device_id))
        except Exception:  # noqa: BLE001 - an address lookup must never break a send
            return []
        return sorted(found, key=lambda a: 0 if network_of_host(a.host, a.kind) == NET_LAN else 1)

    def reach(self, device_id: str) -> str | None:
        """``lan`` or ``tailnet`` if a direct send to the device may be tried now."""
        peer = self._peer(device_id)
        if self._clock() < peer.failed_until:
            return None
        link = peer.link
        if link is not None and link.connected and peer.net is not None:
            return peer.net
        found = self.candidates(device_id)
        if not found:
            return None
        return network_of_host(found[0].host, found[0].kind)

    def open_ids(self) -> set[str]:
        with self._lock:
            return {d for d, p in self._peers.items() if p.link is not None and p.link.connected}

    def failed(self, device_id: str) -> bool:
        return self._clock() < self._peer(device_id).failed_until

    def mark_failed(self, device_id: str, reason: str) -> None:
        peer = self._peer(device_id)
        peer.failed_until = self._clock() + FAILED_FOR_S
        logger.info("direct path to %s failed (%s): the hub carries its items for %.0f s",
                    device_id, reason, FAILED_FOR_S)
        self._drop(peer)

    # -- sending -----------------------------------------------------------------------

    def _on_ack(self, peer: _Peer, event: dict[str, Any]) -> None:
        if event.get("event") in ("held", "ack"):
            with peer.cond:
                peer.held[event["id"]] = None
                while len(peer.held) > 64:
                    peer.held.pop(next(iter(peer.held)))
                peer.cond.notify_all()

    def _connect(self, device_id: str, peer: _Peer) -> Link | None:
        link = peer.link
        if link is not None and link.connected:
            return link
        self._drop(peer)
        for addr in self.candidates(device_id):
            net = network_of_host(addr.host, addr.kind)
            candidate = Link(
                url=addr.websocket_url,
                token=self._token,
                hello=self._hello(),
                max_frame_bytes=self._max_frame_bytes,
                reconnect=False,
                connect_timeout=CONNECT_TIMEOUT_S[net],
                thread_name=f"meshcore-peer-{device_id}",
                on_ack=lambda event, p=peer: self._on_ack(p, event),
                # Nothing is expected back but answers; never keep a frame (B81).
                on_payload=lambda _sender, _payload: None,
                keepalive=self._keepalive,
            )
            candidate.set_on_connected(lambda c=candidate: self._said_hello(c))
            try:
                candidate.connect()
            except LinkError:
                candidate.close()
                continue
            if self._closed:
                candidate.close()
                return None
            peer.link, peer.net = candidate, net
            return candidate
        return None

    @staticmethod
    def _said_hello(link: Link) -> None:
        try:
            link.send_control(encode_ack_sub(2))
        except Exception:  # noqa: BLE001 - the send then fails and falls back
            pass

    def send(self, device_id: str, frame: bytes, version: StateVersion) -> SendResult:
        """Send one item to one device and wait until its server holds it. Blocking: run
        it off the app's thread. Never raises."""
        start = self._clock()
        peer = self._peer(device_id)
        if self._closed:
            return SendResult(device_id, False, "closed")
        with peer.lock:
            link = self._connect(device_id, peer)
            if link is None:
                self.mark_failed(device_id, "no address answered")
                return SendResult(device_id, False, "no address answered",
                                  seconds=self._clock() - start)
            net = peer.net
            peer.last_used = self._clock()
            with peer.cond:
                peer.held.pop(version, None)
            try:
                link.send(frame)
            except LinkError as exc:
                # A large frame takes longer to leave than send() waits; the write goes on
                # in the link's loop, so a timeout here is not a failure. Anything else is.
                if not (isinstance(exc.__cause__, TimeoutError) and link.connected):
                    self.mark_failed(device_id, f"send failed: {exc}")
                    return SendResult(device_id, False, "send failed", net,
                                      self._clock() - start)
            deadline = self._clock() + deadline_for(len(frame))
            with peer.cond:
                while version not in peer.held:
                    if not link.connected:
                        break
                    left = deadline - self._clock()
                    if left <= 0:
                        break
                    peer.cond.wait(min(left, 0.05))
                ok = version in peer.held
            peer.last_used = self._clock()
        if ok:
            return SendResult(device_id, True, "held", net, self._clock() - start)
        reason = "link dropped" if not link.connected else "no answer before the deadline"
        self.mark_failed(device_id, reason)
        return SendResult(device_id, False, reason, net, self._clock() - start)

    def send_many(
        self, frames: dict[str, bytes], version: StateVersion,
        on_result: Callable[[SendResult], None],
    ) -> list[threading.Thread]:
        """Send to every device in ``frames`` at once (one thread each); ``on_result``
        gets each result as it comes."""
        threads = []
        for device_id, frame in frames.items():
            def run(d: str = device_id, f: bytes = frame) -> None:
                result = self.send(d, f, version)
                try:
                    on_result(result)
                except Exception:  # noqa: BLE001
                    logger.debug("direct result callback failed", exc_info=True)

            t = threading.Thread(target=run, name=f"meshcore-direct-{device_id}", daemon=True)
            t.start()
            threads.append(t)
        return threads

    # -- upkeep --------------------------------------------------------------------------

    def _drop(self, peer: _Peer) -> None:
        link, peer.link, peer.net = peer.link, None, None
        if link is not None:
            try:
                link.close()
            except Exception:  # noqa: BLE001
                pass

    def close_idle(self, keep: Iterable[str] = ()) -> None:
        """Close links unused for a while, and links to devices no longer in ``keep``."""
        keep_set = set(keep)
        now = self._clock()
        with self._lock:
            peers = list(self._peers.items())
        for device_id, peer in peers:
            if peer.link is None or not peer.lock.acquire(blocking=False):
                continue
            try:
                if now - peer.last_used > IDLE_CLOSE_S or device_id not in keep_set:
                    self._drop(peer)
            finally:
                peer.lock.release()

    def close(self) -> None:
        self._closed = True
        with self._lock:
            peers = list(self._peers.values())
        for peer in peers:
            self._drop(peer)
