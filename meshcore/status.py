"""Known-device roster and status messages (docs/design/status-protocol.md).

The hub remembers every device it has seen in a group: id, name, kind, when it was last
seen and an identity colour. Whether a device is online is live and is not stored.
Members keep a copy of what the hub tells them, so a device that becomes the hub
carries the same colours. Nothing here ever holds clip content or a hash of it.

Pure Python and stdlib only; it never imports clipsync.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
import threading
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from meshcore.messages import (
    CONTROL_STATUS_FLOW,
    CONTROL_STATUS_ROSTER,
    CONTROL_STATUS_SUB,
    HELLO_KINDS,
    read_kind,
    wire_kind,
    MAX_DEVICE_ID_CHARS,
    STATUS_VERSION,
)

logger = logging.getLogger("meshcore.status")

__all__ = [
    "KINDS",
    "KnownDevice",
    "KnownDevices",
    "PALETTE",
    "RESERVED_COLORS",
    "ROLE_DEVICE_HUB",
    "ROLE_RELAY",
    "decode_status",
    "encode_status_flow",
    "encode_status_roster",
    "encode_status_sub",
    "infer_kind",
]

# Identity colours, by index. The wire carries the index (0 to 5); each UI maps the name to
# its own theme colour (no hex values here on purpose). Blue, green, yellow (amber) and
# grey are reserved by the UI for the current device, the "I send" lane, the "I receive"
# lane and the hub banner or no-hub state, so they are never identity colours.
PALETTE: tuple[str, ...] = ("purple", "teal", "coral", "pink", "crimson", "brown")
RESERVED_COLORS: tuple[str, ...] = ("blue", "green", "yellow", "amber", "grey", "gray")
KINDS: tuple[str, ...] = HELLO_KINDS  # phone, laptop, relay, other, tablet

ROLE_RELAY = "relay"
ROLE_DEVICE_HUB = "device-hub"
HUB_ROLES = (ROLE_RELAY, ROLE_DEVICE_HUB)

MAX_KNOWN_DEVICES = 64
_MAX_NAME_CHARS = 128

_PHONE_WORDS = ("phone", "android", "pixel", "galaxy", "mobile", "tablet")
_LAPTOP_WORDS = ("laptop", "notebook", "desktop", "macbook", "thinkpad", "workstation")
_RELAY_WORDS = ("relay", "tv box", "tv-box", "tvbox", "rk3188", "hub")


def infer_kind(device_id: str, name: str = "") -> str:
    """Best guess of a device's kind from its id and name, for members that do not say.

    The Android app does not send a kind yet, so the hub guesses: a plain heuristic on
    the words in the id and name. A device that sends ``kind`` in its hello is never
    guessed.
    """
    text = f"{device_id} {name}".lower()
    for words, kind in ((_RELAY_WORDS, "relay"), (_PHONE_WORDS, "phone"), (_LAPTOP_WORDS, "laptop")):
        if any(word in text for word in words):
            return kind
    return "other"


def _now_ms() -> int:
    return int(time.time() * 1000)


@dataclass(frozen=True)
class KnownDevice:
    """One device the group has seen."""

    id: str
    name: str
    kind: str
    color: int
    last_seen: int  # ms since the epoch (hub's clock)
    color_at: int  # ms since the epoch when the colour was assigned

    def to_json(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            **wire_kind(self.kind),
            "color": self.color,
            "last_seen": self.last_seen,
            "color_at": self.color_at,
        }

    @staticmethod
    def from_json(data: Any) -> "KnownDevice | None":
        """Validate one untrusted entry; ``None`` if it is not usable."""
        if not isinstance(data, Mapping):
            return None
        device_id, name, kind = data.get("id"), data.get("name"), read_kind(data)
        color, last_seen = data.get("color"), data.get("last_seen")
        color_at = data.get("color_at", last_seen)
        if not isinstance(device_id, str) or not (1 <= len(device_id) <= MAX_DEVICE_ID_CHARS):
            return None
        if not isinstance(name, str) or not name.strip():
            name = device_id
        name = name.strip()[:_MAX_NAME_CHARS]
        if kind is None:
            kind = "other"
        for number in (color, last_seen, color_at):
            if isinstance(number, bool) or not isinstance(number, int):
                return None
        if not (0 <= color < len(PALETTE)) or last_seen < 0 or color_at < 0:
            return None
        return KnownDevice(device_id, name, kind, color, last_seen, color_at)


class KnownDevices:
    """The group's remembered devices: stable colours, optional file on disk.

    ``path`` is the JSON file (mode 0600, replaced atomically); ``None`` keeps it in memory.
    Colours are handed out the first time a device is seen and never change afterwards:
    the lowest unused palette index while one is free, then the least used.
    """

    def __init__(
        self,
        path: Path | str | None = None,
        *,
        clock: Callable[[], int] = _now_ms,
        max_devices: int = MAX_KNOWN_DEVICES,
    ) -> None:
        self._path = Path(path) if path is not None else None
        self._clock = clock
        self._max = max_devices
        self._lock = threading.RLock()
        self._devices: dict[str, KnownDevice] = {}
        self._load()

    # -- reading -----------------------------------------------------------------

    def get(self, device_id: str) -> KnownDevice | None:
        with self._lock:
            return self._devices.get(device_id)

    def entries(self) -> list[KnownDevice]:
        """Every known device in a stable order: first seen first."""
        with self._lock:
            return sorted(self._devices.values(), key=lambda d: (d.color_at, d.id))

    def to_json(self) -> list[dict[str, Any]]:
        return [d.to_json() for d in self.entries()]

    def view(self, online: Iterable[str]) -> list[dict[str, Any]]:
        """The wire form of the roster: each device with its live ``online`` flag.

        An online device's ``last_seen`` is now.
        """
        live = set(online)
        now = self._clock()
        out = []
        for device in self.entries():
            is_on = device.id in live
            out.append(
                {
                    "id": device.id,
                    "name": device.name,
                    "kind": device.kind,
                    "color": device.color,
                    "online": is_on,
                    "last_seen": now if is_on else device.last_seen,
                }
            )
        return out

    # -- changing ----------------------------------------------------------------

    def observe(
        self, device_id: str, name: str | None = None, kind: str | None = None
    ) -> bool:
        """Note that a device is here now. Returns True if the roster visibly changed
        (a new device, or a new name or kind)."""
        if not isinstance(device_id, str) or not (1 <= len(device_id) <= MAX_DEVICE_ID_CHARS):
            return False
        name = (name or "").strip()[:_MAX_NAME_CHARS] or device_id
        now = self._clock()
        with self._lock:
            old = self._devices.get(device_id)
            if old is None:
                chosen = kind if kind in KINDS else infer_kind(device_id, name)
                self._devices[device_id] = KnownDevice(
                    device_id, name, chosen, self._next_color(), now, now
                )
                self._trim(keep=device_id)
                changed = True
            else:
                new_kind = old.kind
                if kind in KINDS:
                    new_kind = kind
                elif old.kind == "other":
                    new_kind = infer_kind(device_id, name)
                updated = replace(old, name=name, kind=new_kind, last_seen=now)
                changed = (updated.name, updated.kind) != (old.name, old.kind)
                self._devices[device_id] = updated
            self._save()
            return changed

    def mark_seen(self, device_id: str) -> None:
        """Record that a device was seen just now (called when it goes away)."""
        with self._lock:
            old = self._devices.get(device_id)
            if old is not None:
                self._devices[device_id] = replace(old, last_seen=self._clock())
                self._save()

    def touch(self, device_ids: Iterable[str]) -> None:
        """Bring ``last_seen`` of devices that are online up to now, so a hub that dies
        while they are connected does not remember an old time. One write for all."""
        now = self._clock()
        with self._lock:
            touched = False
            for device_id in device_ids:
                old = self._devices.get(device_id)
                if old is not None and old.last_seen < now:
                    self._devices[device_id] = replace(old, last_seen=now)
                    touched = True
            if touched:
                self._save()

    def merge(self, entries: Iterable[Any]) -> bool:
        """Fold in entries from another copy (a hub's roster, or a member's cache).

        Per device: the colour that was assigned first wins (smaller ``color_at``, then
        the smaller index), so every copy ends on the same colour; the name, kind and
        ``last_seen`` come from whichever copy saw the device last. Invalid entries are
        skipped. Returns True if anything changed.
        """
        changed = False
        with self._lock:
            for count, raw in enumerate(entries):
                if count >= self._max:
                    break
                incoming = KnownDevice.from_json(raw)
                if incoming is None:
                    continue
                old = self._devices.get(incoming.id)
                if old is None:
                    self._devices[incoming.id] = incoming
                    self._trim(keep=incoming.id)
                    changed = True
                    continue
                first = min((old.color_at, old.color), (incoming.color_at, incoming.color))
                newer = incoming if incoming.last_seen > old.last_seen else old
                merged = KnownDevice(
                    old.id, newer.name, newer.kind, first[1], max(old.last_seen, incoming.last_seen), first[0]
                )
                if merged != old:
                    self._devices[old.id] = merged
                    changed = True
            if changed:
                self._save()
        return changed

    # -- internals ---------------------------------------------------------------

    def _next_color(self) -> int:
        counts = [0] * len(PALETTE)
        for device in self._devices.values():
            counts[device.color] += 1
        return min(range(len(PALETTE)), key=lambda index: (counts[index], index))

    def _trim(self, *, keep: str) -> None:
        while len(self._devices) > self._max:
            oldest = min(
                (d for d in self._devices.values() if d.id != keep),
                key=lambda d: (d.last_seen, d.id),
            )
            del self._devices[oldest.id]

    def _load(self) -> None:
        if self._path is None:
            return
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except (OSError, ValueError) as exc:
            logger.warning("known devices file %s is unreadable (%s); starting empty", self._path, type(exc).__name__)
            return
        items = data.get("devices") if isinstance(data, Mapping) else None
        for raw in items if isinstance(items, list) else ():
            device = KnownDevice.from_json(raw)
            if device is not None and len(self._devices) < self._max:
                self._devices[device.id] = device

    def _save(self) -> None:
        if self._path is None:
            return
        payload = json.dumps({"v": 1, "devices": self.to_json()}, separators=(",", ":"))
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(prefix=self._path.name + ".", dir=self._path.parent)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    handle.write(payload)
                os.chmod(tmp, 0o600)
                os.replace(tmp, self._path)
            except BaseException:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
                raise
        except OSError as exc:
            # Remembering is a convenience: a full or read-only disk must not stop the hub.
            logger.warning("cannot save known devices to %s: %s", self._path, type(exc).__name__)


# -- messages ---------------------------------------------------------------------


def encode_status_sub(known: Iterable[Mapping[str, Any]] | None = None) -> str:
    """The member's opt-in to the status feed, with the roster it remembers."""
    data: dict[str, Any] = {"type": CONTROL_STATUS_SUB, "v": STATUS_VERSION}
    if known is not None:
        data["known"] = list(known)
    return json.dumps(data, sort_keys=True, separators=(",", ":"))


def encode_status_roster(
    *,
    you: str,
    hub: Mapping[str, Any] | None,
    devices: list[dict[str, Any]],
    now_ms: int,
) -> str:
    return json.dumps(
        {
            "type": CONTROL_STATUS_ROSTER,
            "v": STATUS_VERSION,
            "time": now_ms,
            "you": you,
            "hub": dict(hub) if hub is not None else None,
            "devices": [{**d, **wire_kind(d["kind"])} for d in devices],
        },
        sort_keys=True,
        separators=(",", ":"),
    )


def encode_status_flow(
    *,
    direction: str,
    peers: list[str] | str,
    mime: str | None,
    nbytes: int,
    now_ms: int,
    item: list[Any] | None = None,
    confirms: list[str] | None = None,
    clip: list[Any] | None = None,
) -> str:
    """A flow event for one device: ``out`` and ``arrived`` list ``to``, ``in`` names ``from``.

    ``item`` (the item's ID) and ``confirms`` (who in ``to`` will confirm arrival) are
    only for a member that opted in to delivery acks. The ID travels twice, as ``item``
    and as ``clip`` (its name before the library cut, which older members read);
    ``clip=`` is the old keyword for ``item=``.
    """
    if item is None:
        item = clip
    data: dict[str, Any] = {
        "type": CONTROL_STATUS_FLOW,
        "v": STATUS_VERSION,
        "dir": direction,
        "mime": mime,
        "bytes": nbytes,
        "time": now_ms,
    }
    if direction == "in":
        data["from"] = peers
    else:
        data["to"] = peers
    if item is not None:
        data["item"] = item
        data["clip"] = item
    if confirms is not None:
        data["confirms"] = confirms
    return json.dumps(data, sort_keys=True, separators=(",", ":"))


def _valid_hub(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, Mapping):
        return None
    hub_id, name, role = raw.get("id"), raw.get("name"), raw.get("role")
    if not isinstance(hub_id, str) or not hub_id or role not in HUB_ROLES:
        return None
    return {"id": hub_id, "name": name if isinstance(name, str) and name else hub_id, "role": role}


def decode_status(msg_type: str, data: Mapping[str, Any]) -> dict[str, Any] | None:
    """Validate a status message from the hub and return it as an event dict.

    ``None`` means "ignore it": a version this code does not know, or a message that is
    not well formed. Unknown extra fields are dropped (a later version may add them).
    """
    version = data.get("v")
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        return None
    if version > STATUS_VERSION:
        return None
    now = data.get("time")
    if msg_type == CONTROL_STATUS_ROSTER:
        devices = data.get("devices")
        if not isinstance(devices, list):
            return None
        clean = []
        for item in devices:
            if not isinstance(item, Mapping):
                continue
            known = KnownDevice.from_json(
                {
                    "id": item.get("id"),
                    "name": item.get("name"),
                    "kind": item.get("kind"),
                    "subkind": item.get("subkind"),
                    "color": item.get("color"),
                    "last_seen": item.get("last_seen"),
                }
            )
            if known is None or not isinstance(item.get("online"), bool):
                continue
            clean.append(
                {
                    "id": known.id,
                    "name": known.name,
                    "kind": known.kind,
                    "color": known.color,
                    "online": item["online"],
                    "last_seen": known.last_seen,
                }
            )
        you = data.get("you")
        return {
            "event": "roster",
            "v": STATUS_VERSION,
            "time": now if isinstance(now, int) and not isinstance(now, bool) else _now_ms(),
            "you": you if isinstance(you, str) else None,
            "hub": _valid_hub(data.get("hub")),
            "devices": clean,
        }
    if msg_type == CONTROL_STATUS_FLOW:
        direction = data.get("dir")
        nbytes = data.get("bytes")
        mime = data.get("mime")
        if direction not in ("out", "in", "arrived"):
            return None
        if isinstance(nbytes, bool) or not isinstance(nbytes, int) or nbytes < 0:
            return None
        event: dict[str, Any] = {
            "event": "flow",
            "v": STATUS_VERSION,
            "dir": direction,
            "mime": mime if isinstance(mime, str) else None,
            "bytes": nbytes,
            "time": now if isinstance(now, int) and not isinstance(now, bool) else _now_ms(),
        }
        if direction == "in":
            sender = data.get("from")
            if not isinstance(sender, str) or not sender:
                return None
            event["from"] = sender
        else:
            to = data.get("to")
            if not isinstance(to, list) or not all(isinstance(x, str) for x in to):
                return None
            event["to"] = list(to)
        item = data.get("item", data.get("clip"))
        if isinstance(item, list) and len(item) == 3:
            event["item"] = list(item)
            event["clip"] = list(item)  # the feed's version 1 name
        confirms = data.get("confirms")
        if isinstance(confirms, list) and all(isinstance(x, str) for x in confirms):
            event["confirms"] = list(confirms)
        return event
    return None
