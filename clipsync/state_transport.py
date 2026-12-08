"""Transport adapter connecting clipsync to meshcore.Node via state channel."""

from __future__ import annotations

import collections
import threading
from typing import Any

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

    def _on_node_clip(self, key: str, version: StateVersion, payload: bytes) -> None:
        if key == self._key:
            frame = _Received(payload)
            frame.version = version
            with self._inbox_lock:
                self._inbox.append(frame)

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
