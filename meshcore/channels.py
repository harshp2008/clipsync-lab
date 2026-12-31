"""The app interface of the sync library: state channels and event channels.

``docs/design/coordination-v2.md`` section 2, built in plan Part 1a (2026-12-31)::

    ch = node.state_channel("clipboard")              # latest value wins, converges
    ch = node.event_channel("notifications", ttl=600) # once each, queued while offline
    ch.publish(payload, to=None)
    ch.on_receive(fn(sender_id, payload))

A channel is a name on top of a :class:`meshcore.node.Node`. The payload is opaque bytes:
the library never looks inside it. Pure Python and stdlib only; it never imports clipsync.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Callable, Iterable

from meshcore.coordination import StateVersion

if TYPE_CHECKING:  # pragma: no cover
    from meshcore.node import Node

__all__ = ["EventChannel", "StateChannel"]


class StateChannel:
    """One key of the group's state: the newest write wins on every device."""

    def __init__(self, node: "Node", name: str) -> None:
        self.node = node
        self.name = name

    def publish(
        self, payload: bytes, *, to: Iterable[str] | None = None, mime: str | None = None
    ) -> None:
        self.node.publish_state(self.name, payload, to=to, mime=mime)

    def on_receive(self, callback: Callable[[str, bytes], None]) -> None:
        """``callback(author, payload)`` for each newer value from another device."""
        name = self.name

        def deliver(key: str, version: StateVersion, payload: bytes) -> None:
            if key == name:
                callback(version.author, payload)

        self.node.on_item(deliver)

    @property
    def value(self) -> bytes | None:
        return self.node.get_state(self.name)


class EventChannel:
    """Events: each reaches each addressed device once, even one that was offline when it
    was sent, unless ``ttl`` seconds pass first. Nothing is kept as a value."""

    def __init__(self, node: "Node", name: str, ttl: int = 600) -> None:
        self.node = node
        self.name = name
        self.ttl = ttl

    def publish(
        self, payload: bytes, *, to: Iterable[str] | None = None, mime: str | None = None
    ) -> StateVersion:
        return self.node.publish_event(self.name, payload, ttl=self.ttl, to=to, mime=mime)

    def on_receive(self, callback: Callable[[str, bytes], None]) -> None:
        """``callback(author, payload)`` for each new event on this channel."""
        name = self.name

        def deliver(channel: str, author: str, payload: bytes) -> None:
            if channel == name:
                callback(author, payload)

        self.node.on_event(deliver)
