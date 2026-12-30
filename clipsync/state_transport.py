"""Transport adapter connecting clipsync to meshcore.Node via state channel."""

from __future__ import annotations

import collections
import threading
from typing import Any, Callable

from clipsync.notices import Announce, parse_announce
from clipsync.transport import FrameTooLarge, Transport, TransportError
from meshcore.coordination import StateVersion
from meshcore.node import Node, NodeError

__all__ = ["MeshStateTransport"]


class _Received(bytes):
    """A received frame that remembers which clip it is, to confirm it once applied."""

    version: StateVersion | None = None


class MeshStateTransport:
    """Implements Transport protocol over Node's state channel API."""

    def __init__(self, node: Node, key: str = "clipboard") -> None:
        self._node: Node = node
        self._key: str = key
        self._inbox: collections.deque[bytes] = collections.deque()
        self._inbox_lock = threading.Lock()
        self._node.on_clip(self._on_node_clip)
        # The engine calls ack() for what it applies, and recv() every poll.
        self._node.enable_acks()
        # 2026-12-18: image announces travel on the data channel (see clipsync.notices).
        self._announce_listeners: list[Callable[[Announce, str | None], None]] = []
        self._node.on_receive(self._on_node_data)
        # What group_has_clip() answers (B68).
        self._clip_seen = False
        self._hub_answered = False
        self._node.on_status(self._on_node_status)

    def _on_node_clip(self, key: str, version: StateVersion, payload: bytes) -> None:
        if key == self._key:
            self._clip_seen = True
            frame = _Received(payload)
            frame.version = version
            with self._inbox_lock:
                self._inbox.append(frame)

    def _on_node_status(self, event: dict[str, Any]) -> None:
        # A hub answers state_sync with its stored clip and then, on the same connection,
        # with its first roster (meshcore/node.py _on_link_connected). Rosters of our own
        # hub server name this device as the hub (or no hub): they tell nothing new.
        if event.get("event") == "roster":
            hub = event.get("hub")
            if isinstance(hub, dict) and hub.get("id") not in (None, self._node.device_id):
                self._hub_answered = True

    def group_has_clip(self) -> bool | None:
        """Whether the group held a clip when this device joined it.

        ``None`` until a hub has answered: not connected yet, or this device is its own
        hub, or its hub does not know the status feed.
        """
        answered = self._hub_answered  # before _clip_seen: the clip comes first
        if self._clip_seen:
            return True
        return False if answered else None

    def _on_node_data(self, sender_id: str | None, payload: bytes) -> None:
        info = parse_announce(payload)
        if info is None:
            return
        for listener in list(self._announce_listeners):
            try:
                listener(info, sender_id)
            except Exception:  # noqa: BLE001 - a notice must never break sync
                pass

    def on_incoming(self, listener: Callable[[dict[str, Any]], None]) -> None:
        """Call ``listener(event)`` for the early signal of a clip on its way to this
        device (meshcore.coming): ``{"event": "coming", "version", "wire_bytes", "mime",
        "phase"}`` or ``{"event": "dropped", "version", "reason"}``. From the link thread
        or the hub's loop; turns the early signal on for this node."""

        def coming(key: str, version: StateVersion, wire_bytes: int, mime: str | None, phase: str) -> None:
            if key == self._key:
                listener({"event": "coming", "version": version, "wire_bytes": wire_bytes,
                          "mime": mime, "phase": phase})

        def dropped(key: str, version: StateVersion, reason: str) -> None:
            if key == self._key:
                listener({"event": "dropped", "version": version, "reason": reason})

        self._node.on_state_coming(coming)
        self._node.on_state_dropped(dropped)

    def on_announce(self, listener: Callable[[Announce, str | None], None]) -> None:
        """Call ``listener(info, sender_id)`` for each image announced to the group."""
        self._announce_listeners.append(listener)

    def announce(self, data: bytes) -> None:
        """Send an image announce on the data channel (best effort)."""
        try:
            self._node.publish(data)
        except NodeError as exc:
            raise TransportError(str(exc)) from exc

    def ack(self, frame: bytes) -> None:
        """The clip in ``frame`` (as returned by :meth:`recv`) is on the clipboard."""
        version = getattr(frame, "version", None)
        if version is not None:
            self._node.ack_state(version)

    @property
    def node(self) -> Node:
        return self._node

    @property
    def connected(self) -> bool:
        """Mirror the underlying Node's connected state."""
        return self._node.connected

    def __enter__(self) -> MeshStateTransport:
        self.connect()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: Any,
    ) -> None:
        self.close()

    def connect(self) -> None:
        """Start the underlying Node."""
        self._node.start()

    def close(self) -> None:
        """Stop the underlying Node."""
        self._node.stop()

    # The engine passes ``to`` and ``mime`` only to a transport that says it takes them.
    accepts_meta = True

    def send(
        self,
        frame: bytes | bytearray | memoryview,
        *,
        to: list[str] | None = None,
        mime: str | None = None,
    ) -> None:
        """Publish a state frame via the Node, mapping NodeError to FrameTooLarge or TransportError.

        ``to`` addresses the clip to those device ids (``None``: everyone) and ``mime`` is
        its content type; both travel in the clear header, never the content.
        """
        try:
            self._node.publish_state(self._key, frame, to=to, mime=mime)
        except NodeError as exc:
            msg = str(exc)
            if "too large" in msg.lower():
                raise FrameTooLarge(msg) from exc
            raise TransportError(msg) from exc

    def recv(self) -> list[bytes]:
        """Drain received payload frames in FIFO order (and resend what is unconfirmed)."""
        self._node.tick_delivery()
        with self._inbox_lock:
            frames = list(self._inbox)
            self._inbox.clear()
            return frames
