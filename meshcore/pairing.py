"""Adding a device with a one-time code: the exchange itself, without any I/O.

Design, and what it does and does not protect: docs/design/easy-setup.md, section 3.

A new device is a :class:`Joiner`; a device that is already in the group is an
:class:`Approver`. The hub between them only passes small JSON messages along
(:mod:`meshcore.enroll` and the hub's ``/pair`` path) and is not trusted. Nothing secret
is in any message except inside the sealed grant, and no error text here quotes one.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import time
from typing import Any, Callable, Mapping
import urllib.parse

from meshcore.crypto import (
    MeshCryptoError,
    PrivateKey,
    check_public_key,
    hkdf_sha256,
    mac_sha256,
    open_box,
    seal_box,
    verify_signature,
)

__all__ = [
    "ALG",
    "Approver",
    "CODE_LIFETIME_S",
    "Joiner",
    "MAX_WRONG_CODES",
    "PairingError",
    "WrongCode",
    "clean_device_id",
    "clean_name",
    "fingerprint",
    "format_code",
    "make_info",
    "new_code",
    "new_room",
    "normalize_code",
    "pair_uri",
    "parse_info",
    "parse_pair_uri",
    "parse_record",
]

ALG = "p256-pbkdf2-1"
# No 0/O, 1/I/L. The same alphabet as Harsh's MCP gateway codes.
CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
CODE_CHARS = 8
CODE_LIFETIME_S = 600.0
MAX_WRONG_CODES = 5
PBKDF2_ROUNDS = 600_000

ROLE_DEVICE = "device"
ROLE_RELAY = "relay"
ROLES = (ROLE_DEVICE, ROLE_RELAY)
KINDS = ("phone", "tablet", "laptop", "relay", "other")

_ID_RE = re.compile(r"[a-z0-9][a-z0-9._-]{0,62}")
_ROOM_RE = re.compile(r"[0-9a-f]{32}")
_ADDR_RE = re.compile(r"[A-Za-z0-9.:\[\]_-]{1,255}")
_MAX_INFO_CHARS = 3000
_MAX_ADDRS = 4


class PairingError(Exception):
    """The exchange cannot go on. The text is safe to show and to log."""


class WrongCode(PairingError):
    """The other side does not know the code (or is not who it says)."""

    def __init__(self, left: int) -> None:
        super().__init__("wrong code" if left > 0 else "too many wrong codes: start again")
        self.left = left


# -- small helpers ------------------------------------------------------------------


def new_code() -> str:
    return "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_CHARS))


def new_room() -> str:
    return secrets.token_hex(16)


def format_code(code: str) -> str:
    return f"{code[:4]}-{code[4:]}"


def normalize_code(text: str) -> str:
    """What the user typed as a code: any case, spaces and dashes ignored."""
    code = re.sub(r"[\s-]", "", str(text)).upper()
    if len(code) != CODE_CHARS or any(c not in CODE_ALPHABET for c in code):
        raise PairingError(
            f"not a code: a code has {CODE_CHARS} letters and digits, like ABCD-EFGH"
        )
    return code


def clean_device_id(text: str) -> str:
    """A device id made from a host or device name."""
    out = re.sub(r"[^a-z0-9._-]+", "-", text.strip().lower()).strip("-._")[:40].rstrip("-._")
    return out or "device"


def clean_name(text: Any) -> str:
    """A device name that is safe to print: one line, no control characters."""
    name = "".join(c for c in str(text) if c.isprintable()).strip()[:40]
    return name or "unnamed device"


def fingerprint(public: str) -> str:
    """A short hash of a one-time key, for the QR code."""
    return hashlib.sha256(public.encode("ascii")).hexdigest()[:32]


def _lp(*parts: bytes) -> bytes:
    return b"".join(len(p).to_bytes(4, "big") + p for p in parts)


# -- who is asking ------------------------------------------------------------------


def make_info(
    *,
    device_id: str,
    name: str,
    kind: str,
    role: str,
    sign: str,
    box: str,
    addrs: list[str] | None = None,
    will_hub: bool = False,
) -> str:
    """What a new device says about itself, as the exact text the transcript covers."""
    record = {
        "id": device_id, "name": clean_name(name), "kind": kind, "role": role,
        "sign": sign, "box": box, "addrs": list(addrs or [])[:_MAX_ADDRS], "will_hub": will_hub,
    }
    text = json.dumps(record, sort_keys=True, separators=(",", ":"))
    parse_info(text)
    return text


def parse_record(record: Any) -> dict[str, Any]:
    """A validated device record (only the known fields). Raises PairingError."""
    if not isinstance(record, Mapping):
        raise PairingError("invalid device record")
    device_id, kind, role = record.get("id"), record.get("kind"), record.get("role")
    if not isinstance(device_id, str) or not _ID_RE.fullmatch(device_id):
        raise PairingError("invalid device id")
    if role not in ROLES:
        raise PairingError("invalid device role")
    addrs = record.get("addrs", [])
    if (
        not isinstance(addrs, list)
        or len(addrs) > _MAX_ADDRS
        or not all(isinstance(a, str) and _ADDR_RE.fullmatch(a) for a in addrs)
    ):
        raise PairingError("invalid device addresses")
    try:
        sign, box = check_public_key(record.get("sign")), check_public_key(record.get("box"))
    except MeshCryptoError as exc:
        raise PairingError("invalid device key") from exc
    return {
        "id": device_id,
        "name": clean_name(record.get("name", "")),
        "kind": kind if kind in KINDS else "other",
        "role": role,
        "sign": sign,
        "box": box,
        "addrs": list(addrs),
        "will_hub": record.get("will_hub") is True,
    }


def parse_info(text: Any) -> dict[str, Any]:
    if not isinstance(text, str) or len(text) > _MAX_INFO_CHARS:
        raise PairingError("invalid device record")
    try:
        return parse_record(json.loads(text))
    except ValueError as exc:
        raise PairingError("invalid device record") from exc


# -- the key schedule ---------------------------------------------------------------


class _Keys:
    """Everything derived from the two one-time keys, the code and the transcript."""

    def __init__(
        self, mine: PrivateKey, peer: str, code: str, room: str, pk_j: str, pk_a: str, info: str
    ) -> None:
        self.transcript = hashlib.sha256(
            _lp(
                b"meshcore-pair-1", ALG.encode("ascii"), room.encode("ascii"),
                pk_j.encode("ascii"), pk_a.encode("ascii"), info.encode("utf-8"),
            )
        ).digest()
        stretched = hashlib.pbkdf2_hmac(
            "sha256", code.encode("ascii"), self.transcript, PBKDF2_ROUNDS
        )
        secret = mine.exchange(peer) + stretched

        def derive(label: str) -> bytes:
            return hkdf_sha256(secret, self.transcript, f"meshcore-pair-1 {label}".encode("ascii"))

        self.mac_a = mac_sha256(derive("mac-a"), self.transcript)
        self.mac_j = mac_sha256(derive("mac-j"), self.transcript)
        self.mac_done = mac_sha256(derive("mac-done"), self.transcript)
        self.seal_j = derive("seal-j")

    def __repr__(self) -> str:
        return "_Keys(...)"


def _same(a: Any, b: str) -> bool:
    return isinstance(a, str) and hmac.compare_digest(
        a.encode("utf-8", "replace"), b.encode("ascii")
    )


def _step(message: Any, step: str) -> Mapping[str, Any]:
    if not isinstance(message, Mapping):
        raise PairingError("invalid pairing message")
    if message.get("step") == "reject":
        left = message.get("left")
        if isinstance(left, int) and not isinstance(left, bool) and left >= 0:
            raise WrongCode(left)
        raise PairingError("the other device refused")
    if message.get("step") != step:
        raise PairingError("unexpected pairing message")
    return message


# -- the two sides ------------------------------------------------------------------


class Joiner:
    """The new device. One object is one code: 10 minutes, one join, 5 wrong tries."""

    def __init__(
        self,
        info: str,
        sign_key: PrivateKey,
        *,
        clock: Callable[[], float] = time.monotonic,
        code: str | None = None,
        room: str | None = None,
        key: PrivateKey | None = None,
    ) -> None:
        parse_info(info)
        self.info = info
        self.code = code or new_code()
        self.room = room or new_room()
        self._key = key or PrivateKey()
        self._sign_key = sign_key
        self._clock = clock
        self._deadline = clock() + CODE_LIFETIME_S
        self._left = MAX_WRONG_CODES
        self._session: _Keys | None = None
        self.spent = False

    def __repr__(self) -> str:
        return "Joiner(...)"

    @property
    def public(self) -> str:
        return self._key.public

    @property
    def remaining_s(self) -> float:
        return max(0.0, self._deadline - self._clock())

    @property
    def tries_left(self) -> int:
        return self._left

    def open_message(self) -> dict[str, Any]:
        return {
            "type": "pair_open", "v": 1, "alg": ALG, "room": self.room, "pk": self.public,
            "info": self.info,
        }

    def _usable(self) -> None:
        if self.spent or self._left <= 0:
            raise PairingError("this code is used up: start again")
        if self.remaining_s <= 0:
            raise PairingError("this code has expired: start again")

    def on_accept(self, message: Any) -> dict[str, Any]:
        """Check that the approver knows the code. Returns the answer to send.

        Raises :class:`WrongCode` when it does not; send :meth:`reject_message` then.
        """
        self._usable()
        message = _step(message, "accept")
        # Counted before the check: a caller that gives up half way has used a try.
        self._left -= 1
        peer = message.get("pk")
        try:
            check_public_key(peer)
            keys = _Keys(self._key, peer, self.code, self.room, self.public, peer, self.info)
        except MeshCryptoError as exc:
            raise PairingError("invalid pairing message") from exc
        if not _same(message.get("mac"), keys.mac_a):
            raise WrongCode(self._left)
        self._session = keys
        return {"step": "confirm", "mac": keys.mac_j, "sig": self._sign_key.sign(keys.transcript)}

    def reject_message(self) -> dict[str, Any]:
        return {"step": "reject", "left": self._left}

    def on_grant(self, message: Any) -> dict[str, Any]:
        """Open the grant. The code is spent, whatever comes of it."""
        self._usable()
        message = _step(message, "grant")
        if self._session is None:
            raise PairingError("unexpected pairing message")
        self.spent = True
        try:
            grant = json.loads(
                open_box(self._session.seal_j, message.get("box"), self._session.transcript)
            )
        except (MeshCryptoError, ValueError) as exc:
            raise PairingError("the group data did not open") from exc
        if not isinstance(grant, dict):
            raise PairingError("the group data did not open")
        return grant

    def done_message(self) -> dict[str, Any]:
        if self._session is None:
            raise PairingError("unexpected pairing message")
        return {"step": "done", "mac": self._session.mac_done}


class Approver:
    """A device of the group that lets one waiting device in."""

    def __init__(
        self,
        request: Mapping[str, Any],
        code: str,
        *,
        expect_fingerprint: str | None = None,
        key: PrivateKey | None = None,
    ) -> None:
        room, pk, info = request.get("room"), request.get("pk"), request.get("info")
        if request.get("alg") != ALG:
            raise PairingError("the new device uses another pairing version: update both")
        if not isinstance(room, str) or not _ROOM_RE.fullmatch(room):
            raise PairingError("invalid pairing request")
        self.record = parse_info(info)
        try:
            check_public_key(pk)
        except MeshCryptoError as exc:
            raise PairingError("invalid pairing request") from exc
        if expect_fingerprint is not None and not _same(expect_fingerprint, fingerprint(pk)):
            raise PairingError("this is not the device whose QR code was scanned")
        self.room = room
        self._key = key or PrivateKey()
        self._keys = _Keys(self._key, pk, normalize_code(code), room, pk, self._key.public, info)
        self._confirmed = False

    def __repr__(self) -> str:
        return "Approver(...)"

    def accept_message(self) -> dict[str, Any]:
        return {"step": "accept", "pk": self._key.public, "mac": self._keys.mac_a}

    def on_confirm(self, message: Any) -> None:
        message = _step(message, "confirm")
        if not _same(message.get("mac"), self._keys.mac_j):
            raise WrongCode(0)
        if not verify_signature(self.record["sign"], message.get("sig"), self._keys.transcript):
            raise PairingError("the new device does not hold the key it sent")
        self._confirmed = True

    def grant_message(self, grant: Mapping[str, Any]) -> dict[str, Any]:
        if not self._confirmed:
            raise PairingError("the new device has not proved the code")
        text = json.dumps(grant, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return {"step": "grant", "box": seal_box(self._keys.seal_j, text, self._keys.transcript)}

    def on_done(self, message: Any) -> None:
        if not _same(_step(message, "done").get("mac"), self._keys.mac_done):
            raise PairingError("invalid pairing message")


# -- the QR code --------------------------------------------------------------------


def pair_uri(joiner: Joiner, hub: str | None) -> str:
    """What the new device shows as a QR code. It contains the code: screen only."""
    query = {"c": joiner.code, "r": joiner.room, "f": fingerprint(joiner.public)}
    if hub:
        query["h"] = hub
    return "clipsync://pair?" + urllib.parse.urlencode(query, safe=":")


def parse_pair_uri(text: str) -> dict[str, str]:
    """``{"code", "room", "fingerprint"}`` (and ``hub``) of a scanned QR code."""
    parts = urllib.parse.urlsplit(text.strip())
    query = {k: v[0] for k, v in urllib.parse.parse_qs(parts.query).items()}
    if parts.scheme != "clipsync" or parts.netloc != "pair":
        raise PairingError("not a pairing code")
    if not _ROOM_RE.fullmatch(query.get("r", "")) or not _ROOM_RE.fullmatch(query.get("f", "")):
        raise PairingError("not a pairing code")
    out = {"code": normalize_code(query.get("c", "")), "room": query["r"], "fingerprint": query["f"]}
    if query.get("h") and _ADDR_RE.fullmatch(query["h"]):
        out["hub"] = query["h"]
    return out
