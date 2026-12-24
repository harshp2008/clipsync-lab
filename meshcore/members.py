"""The signed device list of a group, and how a new key reaches the devices that stay.

Design: docs/design/easy-setup.md, section 4. One append-only log per group. Every entry
is signed by a device that was in the group at that point and names the hash of the
entry before it, so the hub between the devices can neither add a device nor hand out a
key of its own. The log holds no secret in the clear.

``create`` starts the list, ``add`` lets a device in, ``remove`` takes one out and
replaces the group's token and key: the new ones are sealed to each remaining device.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import re
import secrets
import threading
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from meshcore.crypto import (
    MeshCryptoError,
    PrivateKey,
    hkdf_sha256,
    mac_sha256,
    seal_for,
    unseal_for,
    verify_signature,
)
from meshcore.pairing import ROLE_DEVICE, PairingError, parse_record

__all__ = [
    "Identity",
    "LogError",
    "MemberLog",
    "MemberStore",
    "forget_group",
    "group_challenge",
    "key_proof",
    "load_group_secrets",
    "save_group_secrets",
    "token_hash",
    "write_private",
]

logger = logging.getLogger("meshcore.members")

MAX_ENTRIES = 500
MAX_ENTRY_CHARS = 64 * 1024
IDENTITY_FILE = "identity.json"

_HASH_RE = re.compile(r"[0-9a-f]{64}")


class LogError(Exception):
    """The device list, or a change to it, is not valid. The text is safe to show."""


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


# -- files --------------------------------------------------------------------------


def write_private(path: Path, text: str) -> None:
    """Replace ``path`` with a 0600 file, never leaving half of one."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = path.with_name(f"{path.name}.{secrets.token_hex(4)}.new")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _group_file(state_dir: Path, kind: str, group_id: str) -> Path:
    return state_dir / f"{kind}.{re.sub(r'[^A-Za-z0-9._-]', '_', group_id)}.json"


def load_group_secrets(state_dir: Path, group_id: str) -> tuple[str, str | None] | None:
    """Token and key from the last change of the group's key; they win over the config."""
    path = _group_file(state_dir, "group", group_id)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        token, key = data["token"], data.get("e2e_key")
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        logger.warning("%s cannot be read: using the config's token and key", path)
        return None
    if not isinstance(token, str) or not token or not (key is None or isinstance(key, str)):
        return None
    return token, key


def save_group_secrets(state_dir: Path, group_id: str, token: str, key: str | None) -> None:
    write_private(
        _group_file(state_dir, "group", group_id), json.dumps({"v": 1, "token": token, "e2e_key": key})
    )


def forget_group(state_dir: Path, group_id: str) -> None:
    """Drop what an earlier membership left behind (the device joins again)."""
    for kind in ("group", "members"):
        _group_file(state_dir, kind, group_id).unlink(missing_ok=True)


class Identity:
    """This device's long-term keys: ``sign`` for its entries, ``box`` to be sent secrets."""

    def __init__(self, sign: PrivateKey, box: PrivateKey) -> None:
        self.sign = sign
        self.box = box

    @classmethod
    def load(cls, state_dir: Path) -> Identity:
        """Read them, or make them on first use."""
        path = state_dir / IDENTITY_FILE
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return cls(PrivateKey.load(data["sign"]), PrivateKey.load(data["box"]))
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise LogError(f"{path} cannot be read") from exc
        made = cls(PrivateKey(), PrivateKey())
        write_private(
            path, json.dumps({"v": 1, "sign": made.sign.dump(), "box": made.box.dump()})
        )
        return made


# -- the log ------------------------------------------------------------------------


def _signed(group_id: str, body: bytes) -> bytes:
    return b"meshcore-log-1\0" + group_id.encode("utf-8") + b"\0" + body


def group_challenge(group_id: str, nonce: str) -> bytes:
    """What a device signs to be let in on ``/group``."""
    return b"meshcore-group-1\0" + group_id.encode("utf-8") + b"\0" + nonce.encode("ascii")


def key_proof(e2e_key: str, group_id: str, body: bytes) -> str:
    """Shows that the writer holds the group's key, which the hub does not have."""
    key = hkdf_sha256(
        e2e_key.encode("utf-8"), hashlib.sha256(group_id.encode("utf-8")).digest(),
        b"meshcore-log-1 proof",
    )
    return mac_sha256(key, body)


class MemberLog:
    """The entries and what they add up to. Not thread-safe (see :class:`MemberStore`)."""

    def __init__(self, group_id: str) -> None:
        self.group_id = group_id
        self.entries: list[dict[str, str]] = []
        self.hashes: list[str] = []
        self.devices: dict[str, dict[str, Any]] = {}
        self.removed: dict[str, tuple[int, dict[str, Any]]] = {}  # id -> (entry count, record)
        self.tokens: list[str] = []  # hashes, oldest first
        self._sealed: dict[str, Any] = {}
        self._sealed_aad = b""
        self.last_remove = 0  # entry count at the last removal

    def __len__(self) -> int:
        return len(self.entries)

    @property
    def head(self) -> str:
        return self.hashes[-1] if self.hashes else ""

    @property
    def token_hash(self) -> str | None:
        return self.tokens[-1] if self.tokens else None

    def copy(self) -> MemberLog:
        out = MemberLog(self.group_id)
        out.entries, out.hashes = list(self.entries), list(self.hashes)
        out.devices, out.removed = dict(self.devices), dict(self.removed)
        out.tokens = list(self.tokens)
        out._sealed, out._sealed_aad = self._sealed, self._sealed_aad
        out.last_remove = self.last_remove
        return out

    # reading

    def append(self, entry: Any) -> None:
        """Check one entry and take it in. Raises :class:`LogError`, changing nothing."""
        if len(self.entries) >= MAX_ENTRIES:
            raise LogError("the device list is full")
        if not isinstance(entry, dict) or not isinstance(entry.get("b"), str):
            raise LogError("invalid entry")
        if len(entry["b"]) > MAX_ENTRY_CHARS:
            raise LogError("entry too large")
        try:
            body = base64.b64decode(entry["b"], validate=True)
            data = json.loads(body)
        except ValueError as exc:
            raise LogError("invalid entry") from exc
        if not isinstance(data, dict) or data.get("v") != 1:
            raise LogError("entry of an unknown version")
        if type(data.get("n")) is not int or data["n"] != len(self.entries) + 1:
            raise LogError("entry out of order")
        if data.get("prev") != self.head:
            raise LogError("entry does not follow the one before it")
        op = data.get("op")
        record: dict[str, Any] | None = None
        if op in ("create", "add"):
            try:
                record = parse_record(data.get("device"))
            except PairingError as exc:
                raise LogError(str(exc)) from exc
            if record["role"] != ROLE_DEVICE:
                raise LogError("only devices are listed")
        if op == "create":
            if self.entries or record is None:
                raise LogError("the list exists already")
            signer = record
        else:
            by = data.get("by")
            found = self.devices.get(by) if isinstance(by, str) else None
            if found is None:
                raise LogError("entry by a device that is not in the group")
            signer = found
        if not verify_signature(signer["sign"], entry.get("s"), _signed(self.group_id, body)):
            raise LogError("bad signature")
        if op in ("create", "remove"):
            fresh = data.get("token")
            if not isinstance(fresh, str) or not _HASH_RE.fullmatch(fresh):
                raise LogError("invalid token hash")
        if op == "remove":
            gone = data.get("id")
            if not isinstance(gone, str) or not 0 < len(gone) <= 64 or gone == data["by"]:
                raise LogError("invalid removal")
            if data["token"] in self.tokens or not isinstance(data.get("sealed"), dict):
                raise LogError("a removal needs a new token")
            # A device with a manual config is not in the list: then only the key changes,
            # which shuts it out all the same.
            if gone in self.devices:
                self.removed[gone] = (len(self.entries) + 1, self.devices.pop(gone))
            self.tokens.append(data["token"])
            self._sealed = data["sealed"]
            self._sealed_aad = self._aad(data["n"], data["prev"])
            self.last_remove = len(self.entries) + 1
        elif record is not None:
            if op == "add" and (
                record["id"] in self.devices
                or any(d["sign"] == record["sign"] for d in self.devices.values())
            ):
                raise LogError("that device is in the list already")
            if op == "create":
                self.tokens.append(data["token"])
            self.devices[record["id"]] = record
            self.removed.pop(record["id"], None)
        else:
            raise LogError("unknown entry")
        self.entries.append({k: entry[k] for k in ("b", "s", "p") if isinstance(entry.get(k), str)})
        self.hashes.append(hashlib.sha256(body).hexdigest())

    def _aad(self, n: int, prev: str) -> bytes:
        return f"meshcore-log-1 seal\0{self.group_id}\0{n}\0{prev}".encode("utf-8")

    def created_with(self, e2e_key: str | None) -> bool:
        """Whether whoever started the list held the group's key (the hub does not)."""
        if not self.entries:
            return False
        first = self.entries[0]
        if e2e_key is None:
            return "p" not in first
        return first.get("p") == key_proof(e2e_key, self.group_id, base64.b64decode(first["b"]))

    def device_by_key(self, sign: str) -> dict[str, Any] | None:
        return next((d for d in self.devices.values() if d["sign"] == sign), None)

    def last_id_of(self, sign: str) -> str | None:
        """The id a device with this key has, or had before it was taken out."""
        listed = self.device_by_key(sign)
        if listed is not None:
            return listed["id"]
        gone = [(n, d["id"]) for n, d in self.removed.values() if d["sign"] == sign]
        return max(gone)[1] if gone else None

    def removal_of(self, sign: str) -> int | None:
        """The entry count at which the device with this key was taken out, if it was."""
        if self.device_by_key(sign) is not None:
            return None
        counts = [n for n, d in self.removed.values() if d["sign"] == sign]
        return max(counts) if counts else None

    def secrets_for(self, device_id: str, box: PrivateKey) -> tuple[str, str | None]:
        """The token and key of the last removal, opened with this device's key."""
        try:
            data = json.loads(unseal_for(box, self._sealed.get(device_id), self._sealed_aad))
            token, key = data["token"], data.get("e2e_key")
        except (MeshCryptoError, ValueError, KeyError, TypeError) as exc:
            raise LogError("the new key is not readable for this device") from exc
        if not isinstance(token, str) or token_hash(token) != self.token_hash:
            raise LogError("the new token does not match the list")
        return token, key if isinstance(key, str) else None

    # writing

    def _entry(self, identity: Identity, fields: dict[str, Any], e2e_key: str | None = None) -> dict[str, str]:
        body = json.dumps(
            {"v": 1, "n": len(self.entries) + 1, "prev": self.head, **fields},
            sort_keys=True, separators=(",", ":"),
        ).encode("utf-8")
        entry = {
            "b": base64.b64encode(body).decode("ascii"),
            "s": identity.sign.sign(_signed(self.group_id, body)),
        }
        if e2e_key is not None:
            entry["p"] = key_proof(e2e_key, self.group_id, body)
        return entry

    def make_create(self, identity: Identity, record: dict[str, Any], token: str, e2e_key: str | None) -> dict[str, str]:
        return self._entry(
            identity, {"op": "create", "device": record, "token": token_hash(token)}, e2e_key
        )

    def make_add(self, identity: Identity, by: str, record: dict[str, Any]) -> dict[str, str]:
        return self._entry(identity, {"op": "add", "by": by, "device": record})

    def make_remove(
        self, identity: Identity, by: str, gone: str, token: str, e2e_key: str | None
    ) -> dict[str, str]:
        plain = json.dumps({"token": token, "e2e_key": e2e_key}).encode("utf-8")
        aad = self._aad(len(self.entries) + 1, self.head)
        sealed = {
            d["id"]: seal_for(d["box"], plain, aad) for d in self.devices.values() if d["id"] != gone
        }
        return self._entry(
            identity,
            {"op": "remove", "by": by, "id": gone, "token": token_hash(token), "sealed": sealed},
        )


class MemberStore:
    """The log of one group on this machine: thread-safe, kept on disk, shared by the
    node and its hub server."""

    def __init__(self, group_id: str, path: Path | None = None) -> None:
        self.group_id = group_id
        self._path = path
        self._lock = threading.RLock()
        self._log = MemberLog(group_id)
        self._callbacks: list[Callable[[MemberLog, MemberLog], None]] = []
        if path is not None:
            self._load(path)

    @classmethod
    def open(cls, state_dir: Path, group_id: str) -> MemberStore:
        return cls(group_id, _group_file(state_dir, "members", group_id))

    @classmethod
    def for_config(cls, state_dir: Path, group_id: str, token: str) -> MemberStore:
        """The stored log, unless the config's token was changed by hand since: then the
        list and the key that came with it are put aside and the config wins."""
        store = cls.open(state_dir, group_id)
        if len(store.log) and token_hash(token) not in store.log.tokens:
            logger.warning("the config has a new token for %s: its old device list is put aside", group_id)
            for kind in ("group", "members"):
                path = _group_file(state_dir, kind, group_id)
                if path.exists():
                    os.replace(path, path.with_name(path.name + ".old"))
            store = cls.open(state_dir, group_id)
        return store

    @classmethod
    def adopt(cls, state_dir: Path, group_id: str, entries: Iterable[Any]) -> MemberStore:
        """Start with the list an approving device sent (its sender is proven)."""
        forget_group(state_dir, group_id)
        store = cls.open(state_dir, group_id)
        store.offer(entries, first=lambda _log: True)
        return store

    def _load(self, path: Path) -> None:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            log = MemberLog(self.group_id)
            for entry in data["entries"]:
                log.append(entry)
            self._log = log
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError, LogError) as exc:
            logger.warning("%s is not valid and is ignored: %s", path, type(exc).__name__)

    def on_change(self, callback: Callable[[MemberLog, MemberLog], None]) -> None:
        """Call ``callback(old, new)`` after every change (on the thread that made it)."""
        self._callbacks.append(callback)

    def off_change(self, callback: Callable[[MemberLog, MemberLog], None]) -> None:
        if callback in self._callbacks:
            self._callbacks.remove(callback)

    @property
    def log(self) -> MemberLog:
        """The log as it is now. Never changed in place: safe to read from any thread."""
        with self._lock:
            return self._log

    def offer(
        self,
        entries: Iterable[Any],
        *,
        first: Callable[[MemberLog], bool] = lambda _log: False,
        from_hub: bool = False,
    ) -> bool:
        """Take ``entries`` (a whole log) if they carry ours on. True when ours changed.

        ``first`` decides about a list for a device that has none yet. Two lists that
        grew apart (two members wrote at the same time, or two hubs did not meet): the
        hub keeps its own, and a member (``from_hub``) goes over to the hub's if nobody
        was removed on its side and the group's token is the same; whoever is missing
        then is added again. Raises :class:`LogError` for a list that is not valid.
        """
        offered = list(entries)
        if len(offered) > MAX_ENTRIES:
            raise LogError("the device list is too long")
        with self._lock:
            old = self._log
            common = 0
            for mine, theirs in zip(old.entries, offered):
                if not isinstance(theirs, dict) or theirs.get("b") != mine["b"]:
                    break
                common += 1
            if common == len(offered):
                return False  # the same, or older than ours
            if common == len(old):
                new = old.copy()
                for entry in offered[common:]:
                    new.append(entry)
                if not len(old) and not first(new):
                    raise LogError("this device list does not belong to our group")
            elif not from_hub:
                return False
            else:
                new = MemberLog(self.group_id)
                for entry in offered:
                    new.append(entry)
                if common == 0 or old.last_remove > common or new.token_hash != old.token_hash:
                    raise LogError("this device list and ours grew apart")
                logger.warning("two device lists grew apart; going on with the hub's")
            if self._path is not None:
                write_private(self._path, json.dumps({"v": 1, "entries": new.entries}))
            self._log = new
        for callback in list(self._callbacks):
            try:
                callback(old, new)
            except Exception:
                logger.warning("device list callback failed", exc_info=True)
        return True
