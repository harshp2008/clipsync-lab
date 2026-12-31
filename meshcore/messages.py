"""Message envelope and Hello structures for meshcore."""

from __future__ import annotations

from dataclasses import dataclass
import json
import re
import struct
from typing import Any, Iterable, Mapping

from meshcore.coordination import StateVersion, validate_state_key

CONTROL_HELLO = "hello"
CONTROL_ROSTER = "roster"
CONTROL_LEAVING = "leaving"
CONTROL_STATE_SYNC = "state_sync"
# Status feed (docs/design/status-protocol.md). Opt-in: a member sends status_sub, and only
# then does the hub send it status_roster and status_flow. Old hubs ignore status_sub.
CONTROL_STATUS_SUB = "status_sub"
CONTROL_STATUS_ROSTER = "status_roster"
CONTROL_STATUS_FLOW = "status_flow"
STATUS_VERSION = 1
# Delivery acks (docs/design/delivery-acks.md), opt-in like the status feed.
CONTROL_ACK_SUB = "ack_sub"
CONTROL_ACK_READY = "ack_ready"
# Version 2 (plan Part 1a, 2026-12-31) has generic names: the library carries any item,
# not only clips. Version 1 names are still sent to a device that asked for version 1
# (the Android app, hubs from before 2026-12-31) and are always accepted.
CONTROL_ITEM_HELD = "held"
CONTROL_ITEM_ACK = "ack"
CONTROL_CLIP_HELD = "clip_held"  # version 1 name of CONTROL_ITEM_HELD
CONTROL_CLIP_ACK = "clip_ack"  # version 1 name of CONTROL_ITEM_ACK
ACK_VERSION = 2  # the highest version spoken here; the range is 1 to this
HELD_TYPES = (CONTROL_ITEM_HELD, CONTROL_CLIP_HELD)
ACK_TYPES = (CONTROL_ITEM_ACK, CONTROL_CLIP_ACK)

ENVELOPE_MAGIC = b"\x00mc2d\x00"
STATE_MAGIC = b"\x00mc2s\x00"
MAX_STATE_HEADER_BYTES = 4096
MAX_TO_IDS = 32
MAX_DEVICE_ID_CHARS = 128
# Channels (coordination-v2 section 2, plan Part 1a). A state frame without "ch" is on a
# state channel (latest value per key wins, the hub keeps it). "ch":"event" frames are
# events: each is delivered once, the hub queues it for an addressed device that is
# offline and drops it after "ttl" seconds; the hub never stores it as the key's value.
CHANNEL_STATE = "state"
CHANNEL_EVENT = "event"
MAX_EVENT_TTL_S = 7 * 24 * 3600
_MIME_RE = re.compile(r"^[a-z0-9][a-z0-9!#$&^_.+-]{0,62}/[a-z0-9][a-z0-9!#$&^_.+-]{0,62}$")


def encode_state_sync() -> str:
    """Encode a state_sync capability announcement control frame."""
    return json.dumps({"type": CONTROL_STATE_SYNC}, sort_keys=True, separators=(",", ":"))


def _check_to(to: Iterable[str]) -> list[str]:
    ids = list(to)
    if len(ids) > MAX_TO_IDS:
        raise ValueError(f"'to' lists {len(ids)} devices, at most {MAX_TO_IDS} are allowed")
    for item in ids:
        if not isinstance(item, str) or not (1 <= len(item) <= MAX_DEVICE_ID_CHARS):
            raise ValueError("'to' must be a list of device ids (1 to 128 characters each)")
    return ids


def _check_mime(mime: Any) -> str:
    if not isinstance(mime, str) or not _MIME_RE.match(mime):
        raise ValueError(f"invalid 'mime' in state header: {mime!r}")
    return mime


def encode_state_frame(
    key: str,
    version: StateVersion,
    body: bytes,
    *,
    to: Iterable[str] | None = None,
    mime: str | None = None,
    channel: str = CHANNEL_STATE,
    ttl: int | None = None,
    direct: Iterable[str] | None = None,
) -> bytes:
    """Encode a state frame with cleartext header and encrypted/raw body.

    ``channel`` is ``"state"`` (the default; nothing extra on the wire) or ``"event"``,
    which needs ``ttl`` (whole seconds, 1 to a week).

    ``direct`` (plan Part 1b-d) lists devices the author already sent this item to
    straight (peer links): a hub that knows the field stores the item and forwards it
    to every other addressed device only. A hub that does not know it forwards to them
    too, and they drop the second copy (same version).

    ``to`` (optional) lists the device ids that should receive the frame; the hub
    forwards it to those only, and a frame without ``to`` goes to everyone (the old
    behaviour). ``mime`` (optional) is the content type, in clear so that the hub can
    report it in flow events; it never carries content.
    """
    validate_state_key(key)
    if not isinstance(version, StateVersion):
        raise ValueError(f"Expected StateVersion, got {type(version).__name__}")
    if not isinstance(body, (bytes, bytearray, memoryview)):
        raise ValueError(f"Expected bytes-like body, got {type(body).__name__}")
    body_bytes = bytes(body)

    hdr_data = {
        "author": version.author,
        "hlc": [version.wall_ms, version.counter],
        "key": key,
        "v": 1,
    }
    if to is not None:
        hdr_data["to"] = _check_to(to)
    if mime is not None:
        hdr_data["mime"] = _check_mime(mime)
    if direct is not None:
        hdr_data["direct"] = _check_to(direct)
    if channel == CHANNEL_EVENT:
        hdr_data["ch"] = CHANNEL_EVENT
        hdr_data["ttl"] = _check_ttl(ttl)
    elif channel != CHANNEL_STATE or ttl is not None:
        raise ValueError(f"unknown channel {channel!r} (or a ttl on a state channel)")
    hdr_bytes = json.dumps(hdr_data, sort_keys=True, separators=(",", ":")).encode("utf-8")
    if len(hdr_bytes) > MAX_STATE_HEADER_BYTES:
        raise ValueError(f"State header size ({len(hdr_bytes)} bytes) exceeds 4 KiB limit")

    return STATE_MAGIC + struct.pack(">I", len(hdr_bytes)) + hdr_bytes + body_bytes


def _check_ttl(ttl: Any) -> int:
    if isinstance(ttl, bool) or not isinstance(ttl, int) or not (1 <= ttl <= MAX_EVENT_TTL_S):
        raise ValueError(f"event 'ttl' must be whole seconds, 1 to {MAX_EVENT_TTL_S}: {ttl!r}")
    return ttl


@dataclass(frozen=True)
class StateFrame:
    """A decoded state frame: its header fields and the (possibly encrypted) body."""

    key: str
    version: StateVersion
    body: bytes
    to: tuple[str, ...] | None = None
    mime: str | None = None
    channel: str = CHANNEL_STATE
    ttl: int | None = None
    # Already sent straight by the author (plan Part 1b-d); None: no such field.
    direct: tuple[str, ...] | None = None

    @property
    def is_event(self) -> bool:
        return self.channel == CHANNEL_EVENT

    def addressed_to(self, device_id: str | None) -> bool:
        """True if a device with this id should get the frame (no ``to`` means everyone)."""
        if self.to is None:
            return True
        return device_id is not None and device_id in self.to

    def via_hub(self, device_id: str | None) -> bool:
        """Addressed to the device and not already sent to it straight by the author."""
        return self.addressed_to(device_id) and not (self.direct and device_id in self.direct)


def decode_state_frame(frame: bytes | bytearray | memoryview) -> tuple[str, StateVersion, bytes]:
    """Decode and strictly validate a binary state frame.

    Returns:
        (key, version, body_bytes)
    Raises:
        ValueError on any format or validation error.
    """
    parsed = decode_state_frame_ex(frame)
    return (parsed.key, parsed.version, parsed.body)


def decode_state_frame_ex(frame: bytes | bytearray | memoryview) -> StateFrame:
    """Decode a state frame, with the optional ``to`` and ``mime`` header fields.

    A malformed ``to`` or ``mime`` makes the whole frame invalid (``ValueError``), as does
    every other malformed header field. Frames without them decode exactly as before.
    """
    raw = bytes(frame)
    magic_len = len(STATE_MAGIC)
    if len(raw) < magic_len + 4:
        raise ValueError("Frame too short for state frame header")
    if not raw.startswith(STATE_MAGIC):
        raise ValueError(f"Invalid state magic: expected {STATE_MAGIC!r}")

    hdr_len = struct.unpack(">I", raw[magic_len : magic_len + 4])[0]
    if hdr_len > MAX_STATE_HEADER_BYTES:
        raise ValueError(f"State header length {hdr_len} exceeds 4 KiB cap")

    start_body = magic_len + 4 + hdr_len
    if len(raw) < start_body:
        raise ValueError("Truncated state frame: frame ends before header completed")

    hdr_bytes = raw[magic_len + 4 : start_body]
    try:
        hdr = json.loads(hdr_bytes.decode("utf-8"))
    except Exception as exc:
        raise ValueError(f"Invalid JSON in state header: {exc}") from exc

    if not isinstance(hdr, dict):
        raise ValueError("State header must be a JSON object")

    if hdr.get("v") != 1:
        raise ValueError(f"Unsupported state protocol version: {hdr.get('v')!r}")

    key = hdr.get("key")
    if not isinstance(key, str):
        raise ValueError("Missing or invalid 'key' in state header")
    validate_state_key(key)

    author = hdr.get("author")
    if not isinstance(author, str) or not author:
        raise ValueError("Missing or empty 'author' in state header")

    hlc = hdr.get("hlc")
    if not isinstance(hlc, (list, tuple)) or len(hlc) != 2:
        raise ValueError("State header 'hlc' must be a 2-element list [wall_ms, counter]")

    wall_ms, counter = hlc[0], hlc[1]
    if isinstance(wall_ms, bool) or not isinstance(wall_ms, int) or wall_ms < 0:
        raise ValueError(f"State hlc wall_ms must be non-negative int, got {wall_ms!r}")
    if isinstance(counter, bool) or not isinstance(counter, int) or counter < 0:
        raise ValueError(f"State hlc counter must be non-negative int, got {counter!r}")

    version = StateVersion(wall_ms=wall_ms, counter=counter, author=author)
    body = raw[start_body:]

    to_value = hdr.get("to")
    to: tuple[str, ...] | None = None
    if to_value is not None:
        if not isinstance(to_value, list):
            raise ValueError("State header 'to' must be a list of device ids")
        to = tuple(_check_to(to_value))
    mime_value = hdr.get("mime")
    mime = _check_mime(mime_value) if mime_value is not None else None
    channel = hdr.get("ch", CHANNEL_STATE)
    ttl: int | None = None
    if channel == CHANNEL_EVENT:
        ttl = _check_ttl(hdr.get("ttl"))
    elif channel != CHANNEL_STATE:
        raise ValueError(f"Unknown channel in state header: {channel!r}")
    direct_value = hdr.get("direct")
    direct: tuple[str, ...] | None = None
    if direct_value is not None:
        if not isinstance(direct_value, list):
            raise ValueError("State header 'direct' must be a list of device ids")
        direct = tuple(_check_to(direct_value))
    return StateFrame(
        key=key, version=version, body=body, to=to, mime=mime, channel=channel, ttl=ttl,
        direct=direct,
    )


def with_header(frame: bytes, **changes: Any) -> bytes:
    """The same frame with header fields changed (``to``, ``direct``), body untouched.
    The author's own frames only: the hub never rewrites what it forwards."""
    parsed = decode_state_frame_ex(frame)
    fields: dict[str, Any] = {
        "to": parsed.to, "mime": parsed.mime, "channel": parsed.channel, "ttl": parsed.ttl,
        "direct": parsed.direct,
    }
    fields.update(changes)
    return encode_state_frame(parsed.key, parsed.version, parsed.body, **fields)


@dataclass(frozen=True)
class Hello:
    """Hello announcement message payload."""

    device_id: str
    name: str
    perm: int | None = None
    temp_rank: int | None = None
    will_hub: bool = True
    group_id: str = "default"
    kind: str | None = None  # one of HELLO_KINDS; optional
    # Takes direct items from peers on its own server (plan Part 1b-d). Sent only when
    # true, so the hello of a device in "hub only" mode is what it was before.
    direct: bool = False


HELLO_KINDS = ("phone", "laptop", "relay", "other", "tablet")


def wire_kind(kind: str) -> dict[str, str]:
    """The JSON fields for a kind. A tablet travels as a phone with a ``subkind``, so a
    peer that does not know tablets still shows a phone."""
    if kind == "tablet":
        return {"kind": "phone", "subkind": "tablet"}
    return {"kind": kind}


def read_kind(data: Mapping[str, Any]) -> str | None:
    """The kind in a hello or a roster entry, or ``None``. An unknown kind is ignored, not
    an error (a newer member may know more), and so is an unknown subkind."""
    kind = data.get("kind")
    if kind == "phone" and data.get("subkind") == "tablet":
        return "tablet"
    return kind if isinstance(kind, str) and kind in HELLO_KINDS else None


def encode_hello(hello: Hello) -> dict[str, Any]:
    """Encode a Hello message into a JSON-serializable dictionary.

    device_id and name are always included.
    perm and temp_rank are only included when not None.
    will_hub is always included.
    group_id is only included when not 'default'.
    """
    data: dict[str, Any] = {
        "device_id": hello.device_id,
        "name": hello.name,
        "will_hub": hello.will_hub,
    }
    if hello.perm is not None:
        data["perm"] = hello.perm
    if hello.temp_rank is not None:
        data["temp_rank"] = hello.temp_rank
    if hello.group_id != "default":
        data["group_id"] = hello.group_id
    if hello.kind is not None:
        data.update(wire_kind(hello.kind))
    if hello.direct:
        data["direct"] = 1
    return data


def decode_hello(data: Mapping[str, Any]) -> Hello:
    """Decode a mapping into a Hello message.

    Absent perm or temp_rank defaults to None.
    Absent will_hub defaults to True.
    Absent or None group_id defaults to 'default'.
    """
    perm = data.get("perm")
    temp_rank = data.get("temp_rank")
    will_hub = data.get("will_hub")
    if will_hub is None:
        will_hub_val = True
    else:
        will_hub_val = bool(will_hub)

    group_id = data.get("group_id")
    if group_id is None or not str(group_id).strip():
        group_id_val = "default"
    else:
        group_id_val = str(group_id).strip()

    return Hello(
        device_id=str(data["device_id"]),
        name=str(data["name"]),
        perm=int(perm) if perm is not None else None,
        temp_rank=int(temp_rank) if temp_rank is not None else None,
        will_hub=will_hub_val,
        group_id=group_id_val,
        kind=read_kind(data),
        direct=data.get("direct") == 1,
    )


def encode_hello_message(hello: Hello) -> str:
    """Encode a Hello message as a compact JSON control text frame."""
    data = encode_hello(hello)
    data["type"] = CONTROL_HELLO
    return json.dumps(data, sort_keys=True, separators=(",", ":"))


def decode_control(text: str | Mapping[str, Any]) -> tuple[str, Any]:
    """Decode a control message from JSON text or an already-decoded mapping.

    Returns:
        (type, payload) tuple.
    Raises:
        ValueError on invalid JSON or unknown control type.
    """
    if isinstance(text, str):
        try:
            data = json.loads(text)
        except Exception as exc:
            raise ValueError(f"Invalid JSON control message: {exc}") from exc
    elif isinstance(text, Mapping):
        data = text
    else:
        raise ValueError(f"Expected str or Mapping, got {type(text).__name__}")

    if not isinstance(data, Mapping):
        raise ValueError("Decoded control message must be a mapping")

    msg_type = data.get("type")
    if not isinstance(msg_type, str):
        raise ValueError("Missing or invalid 'type' in control message")

    if msg_type == CONTROL_HELLO:
        return (CONTROL_HELLO, decode_hello(data))
    if msg_type == CONTROL_ROSTER:
        return (CONTROL_ROSTER, decode_roster(data))
    if msg_type == CONTROL_LEAVING:
        decode_leaving(data)
        return (CONTROL_LEAVING, True)
    if msg_type == CONTROL_STATE_SYNC:
        return (CONTROL_STATE_SYNC, None)
    if msg_type in (CONTROL_STATUS_SUB, CONTROL_STATUS_ROSTER, CONTROL_STATUS_FLOW):
        # The payload is the message itself; meshcore.status validates the fields.
        return (msg_type, dict(data))
    if msg_type in (CONTROL_ACK_SUB, CONTROL_ACK_READY, *HELD_TYPES, *ACK_TYPES):
        return (msg_type, dict(data))  # meshcore.delivery validates the fields

    raise ValueError(f"Unknown control message type: {msg_type!r}")


def encode_roster(hellos: Iterable[Hello]) -> str:
    """Encode an iterable of Hello instances as a compact JSON roster frame."""
    data = {
        "devices": [encode_hello(h) for h in hellos],
        "type": CONTROL_ROSTER,
    }
    return json.dumps(data, sort_keys=True, separators=(",", ":"))


def decode_roster(text: str | Mapping[str, Any]) -> list[Hello]:
    """Decode a roster control message from JSON text or mapping.

    Preserves the order of devices in the message.
    """
    if isinstance(text, str):
        try:
            data = json.loads(text)
        except Exception as exc:
            raise ValueError(f"Invalid JSON roster message: {exc}") from exc
    elif isinstance(text, Mapping):
        data = text
    else:
        raise ValueError(f"Expected str or Mapping, got {type(text).__name__}")

    if not isinstance(data, Mapping):
        raise ValueError("Decoded roster must be a mapping")
    if data.get("type") != CONTROL_ROSTER:
        raise ValueError(f"Expected type {CONTROL_ROSTER!r}, got {data.get('type')!r}")
    devices = data.get("devices")
    if not isinstance(devices, list):
        raise ValueError("Roster 'devices' must be a list")
    return [decode_hello(item) for item in devices]


def encode_leaving() -> str:
    """Encode a leaving control message as a compact JSON frame."""
    return json.dumps({"type": CONTROL_LEAVING}, sort_keys=True, separators=(",", ":"))


def decode_leaving(text: str | Mapping[str, Any]) -> bool:
    """Decode and validate a leaving control message.

    Returns True if valid; raises ValueError otherwise.
    """
    if isinstance(text, str):
        try:
            data = json.loads(text)
        except Exception as exc:
            raise ValueError(f"Invalid JSON leaving message: {exc}") from exc
    elif isinstance(text, Mapping):
        data = text
    else:
        raise ValueError(f"Expected str or Mapping, got {type(text).__name__}")

    if not isinstance(data, Mapping):
        raise ValueError("Decoded leaving message must be a mapping")
    if data.get("type") != CONTROL_LEAVING:
        raise ValueError(f"Expected type {CONTROL_LEAVING!r}, got {data.get('type')!r}")
    return True


def wrap_data_envelope(sender_id: str | None, payload: bytes) -> bytes:
    """Wrap payload in binary data envelope with sender header.

    Format: b"\\x00mc2d\\x00" + 4-byte big-endian header length + JSON {"from": id|None} + payload
    """
    hdr = json.dumps({"from": sender_id}, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return ENVELOPE_MAGIC + struct.pack(">I", len(hdr)) + hdr + payload


def unwrap_data_envelope(frame: bytes) -> tuple[str | None, bytes]:
    """Unwrap binary frame, extracting sender id if data envelope is present.

    Returns:
        (sender_id, payload_bytes).
        If frame is a bare payload (no envelope), returns (None, frame).
    """
    magic_len = len(ENVELOPE_MAGIC)
    if len(frame) >= magic_len + 4 and frame.startswith(ENVELOPE_MAGIC):
        hdr_len = struct.unpack(">I", frame[magic_len : magic_len + 4])[0]
        start_payload = magic_len + 4 + hdr_len
        if len(frame) >= start_payload:
            try:
                hdr_bytes = frame[magic_len + 4 : start_payload]
                hdr = json.loads(hdr_bytes.decode("utf-8"))
                if isinstance(hdr, dict) and "from" in hdr:
                    sender_id = hdr["from"]
                    if sender_id is not None:
                        sender_id = str(sender_id)
                    return (sender_id, frame[start_payload:])
            except Exception:
                pass
    return (None, frame)

