"""The hub's meeting point for a new device and an approving one (``/pair``).

A new device has no token, so it cannot join the group's connection. It opens a "room"
on the path :data:`meshcore.messages.PAIR_PATH` instead, and the hub tells the members
that asked (``pair_sub``) who is waiting. The messages of the exchange
(:mod:`meshcore.pairing`) are passed along unread. The hub learns nothing secret: the
code never travels, and the grant is sealed.

Because anyone can reach this path, everything is limited: rooms, rooms per address,
message sizes, messages per room and the time a room stays open.

:class:`PairBroker` holds only state and decisions. It runs on the hub's event loop and
sends through the callables it is given, so it is tested without a network.
"""

from __future__ import annotations

import json
import re
import time
from typing import Any, Callable, Hashable

from meshcore.messages import CONTROL_PAIR_MSG, CONTROL_PAIR_WAITING

__all__ = [
    "FIRST_MESSAGE_S",
    "MAX_JOINER_MESSAGE_CHARS",
    "MAX_ROOMS",
    "MAX_ROOMS_PER_ADDRESS",
    "PairBroker",
    "ROOM_LIFETIME_S",
    "parse_open",
]

MAX_ROOMS = 8
MAX_ROOMS_PER_ADDRESS = 3
ROOM_LIFETIME_S = 600.0
FIRST_MESSAGE_S = 5.0
MAX_JOINER_MESSAGE_CHARS = 4096  # what a new device may send: open, confirm, reject, done
MAX_MEMBER_MESSAGE_CHARS = 262_144  # a grant carries the device log
MAX_MESSAGES_PER_ROOM = 40

_ROOM_RE = re.compile(r"[0-9a-f]{32}")

Send = Callable[[str], None]


def parse_open(text: Any) -> dict[str, Any] | None:
    """The request in a new device's first message, or ``None`` if it is not one."""
    if not isinstance(text, str) or len(text) > MAX_JOINER_MESSAGE_CHARS:
        return None
    try:
        data = json.loads(text)
    except ValueError:
        return None
    if not isinstance(data, dict) or data.get("type") != "pair_open" or data.get("v") != 1:
        return None
    room, alg, pk, info = data.get("room"), data.get("alg"), data.get("pk"), data.get("info")
    if not isinstance(room, str) or not _ROOM_RE.fullmatch(room):
        return None
    if not isinstance(alg, str) or not (0 < len(alg) <= 32):
        return None
    if not isinstance(pk, str) or not (0 < len(pk) <= 200):
        return None
    if not isinstance(info, str) or not (0 < len(info) <= 3000):
        return None
    return {"room": room, "alg": alg, "pk": pk, "info": info}


class _Room:
    __slots__ = ("request", "send", "address", "opened", "owner", "count")

    def __init__(self, request: dict[str, Any], send: Send, address: str, opened: float) -> None:
        self.request = request
        self.send = send
        self.address = address
        self.opened = opened
        self.owner: Hashable | None = None  # the member that talks to it now
        self.count = 0


class PairBroker:
    """Rooms of waiting devices and the members that may answer them."""

    def __init__(self, *, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._rooms: dict[str, _Room] = {}
        self._joiners: dict[Hashable, str] = {}  # connection -> its room
        self._members: dict[Hashable, Send] = {}

    # -- reading -------------------------------------------------------------------

    def waiting(self) -> list[dict[str, Any]]:
        """The open requests, oldest first."""
        self.expire()
        return [dict(r.request) for r in sorted(self._rooms.values(), key=lambda r: r.opened)]

    def has_room(self, room: str) -> bool:
        return room in self._rooms

    # -- a new device --------------------------------------------------------------

    def open(self, conn: Hashable, address: str, text: Any, send: Send) -> str | None:
        """A new device's first message. Returns ``None`` when the room is open, else why not."""
        self.expire()
        request = parse_open(text)
        if request is None:
            return "invalid request"
        if conn in self._joiners:
            return "one request per connection"
        if request["room"] in self._rooms:
            return "room taken"
        if len(self._rooms) >= MAX_ROOMS:
            return "busy"
        if sum(1 for r in self._rooms.values() if r.address == address) >= MAX_ROOMS_PER_ADDRESS:
            return "busy"
        self._rooms[request["room"]] = _Room(request, send, address, self._clock())
        self._joiners[conn] = request["room"]
        self._tell_waiting()
        return None

    def from_joiner(self, conn: Hashable, text: Any) -> bool:
        """A later message of the new device, for the member that answered it.

        Returns False when the connection must be closed (too big, too many, no room).
        """
        room_id = self._joiners.get(conn)
        room = self._rooms.get(room_id) if room_id is not None else None
        if room is None or not isinstance(text, str) or len(text) > MAX_JOINER_MESSAGE_CHARS:
            return False
        room.count += 1
        if room.count > MAX_MESSAGES_PER_ROOM:
            return False
        try:
            msg = json.loads(text)
        except ValueError:
            return False
        if not isinstance(msg, dict):
            return False
        owner = self._members.get(room.owner) if room.owner is not None else None
        if owner is not None:
            owner(_pair_msg(room_id, msg))
        return True

    def joiner_gone(self, conn: Hashable) -> None:
        room_id = self._joiners.pop(conn, None)
        if room_id is not None and self._rooms.pop(room_id, None) is not None:
            self._tell_waiting()

    # -- a member of a group ---------------------------------------------------------

    def subscribe(self, member: Hashable, send: Send) -> None:
        self._members[member] = send
        send(self._waiting_text())

    def member_gone(self, member: Hashable) -> None:
        self._members.pop(member, None)
        for room in self._rooms.values():
            if room.owner == member:
                room.owner = None

    def from_member(self, member: Hashable, room_id: Any, msg: Any) -> bool:
        """A member's message for a waiting device. False when it was not passed on."""
        self.expire()
        if member not in self._members or not isinstance(room_id, str):
            return False
        room = self._rooms.get(room_id)
        if room is None or not isinstance(msg, dict):
            return False
        text = json.dumps(msg, separators=(",", ":"))
        if len(text) > MAX_MEMBER_MESSAGE_CHARS:
            return False
        room.count += 1
        if room.count > MAX_MESSAGES_PER_ROOM:
            return False
        room.owner = member
        room.send(text)
        return True

    # -- housekeeping ----------------------------------------------------------------

    def expire(self) -> list[Hashable]:
        """Drop rooms older than :data:`ROOM_LIFETIME_S`; returns their connections."""
        now = self._clock()
        old = [rid for rid, r in self._rooms.items() if now - r.opened > ROOM_LIFETIME_S]
        if not old:
            return []
        gone = [conn for conn, rid in self._joiners.items() if rid in old]
        for conn in gone:
            self._joiners.pop(conn, None)
        for rid in old:
            self._rooms.pop(rid, None)
        self._tell_waiting()
        return gone

    def _waiting_text(self) -> str:
        return json.dumps(
            {"type": CONTROL_PAIR_WAITING, "v": 1, "requests": self.waiting()},
            separators=(",", ":"),
        )

    def _tell_waiting(self) -> None:
        text = self._waiting_text()
        for send in list(self._members.values()):
            send(text)


def _pair_msg(room: str, msg: dict[str, Any]) -> str:
    return json.dumps({"type": CONTROL_PAIR_MSG, "room": room, "msg": msg}, separators=(",", ":"))
