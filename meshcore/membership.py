"""The node's part in the signed device list: listing, removing, changing the key.

Mixed into :class:`meshcore.node.Node`. The list itself is in ``meshcore.members``, the
hub's side in ``meshcore.hub``; design: docs/design/easy-setup.md, section 4.
"""

from __future__ import annotations

import dataclasses
import hmac
import json
import logging
import secrets
import threading
import time
from pathlib import Path
from typing import Any, Callable

from meshcore.config import GroupConfig, MeshConfig
from meshcore.coordination import StateEntry, StateRegister
from meshcore.crypto import GroupCipher, new_group_key
from meshcore.enroll import catch_up
from meshcore.link import Link, LinkError
from meshcore.members import (
    Identity,
    LogError,
    MemberLog,
    MemberStore,
    key_proof,
    load_group_secrets,
    save_group_secrets,
    token_hash,
)
from meshcore.messages import (
    CONTROL_GROUP_HELLO,
    CONTROL_GROUP_LOG,
    CONTROL_GROUP_SUB,
    decode_state_frame_ex,
    encode_state_frame,
)
from meshcore.pairing import ROLE_DEVICE, PairingError, make_info, parse_info

__all__ = ["Membership"]

logger = logging.getLogger("meshcore.membership")

# How long a change of the device list may take, and how often a refused device asks.
LIST_CHANGE_S = 10.0
CATCH_UP_EVERY_S = 5.0
HUB_REKEY_DELAY_S = 1.0
JOIN_AGAIN = "To use it in the group again, join again with a code."


def _hello_text(info: str, head: str) -> bytes:
    """What a device that asks to be listed proves the group key over."""
    return b"hello\0" + info.encode("utf-8") + b"\0" + head.encode("ascii")


def _encrypted_again(key: str, entry: StateEntry, cipher: GroupCipher) -> StateEntry:
    """A stored value with its frame made with a new group key."""
    to = mime = None
    if entry.frame_bytes is not None:
        try:
            old = decode_state_frame_ex(entry.frame_bytes)
            to, mime = old.to, old.mime
        except ValueError:
            pass
    frame = encode_state_frame(key, entry.version, cipher.encrypt(entry.payload), to=to, mime=mime)
    return StateEntry(entry.version, entry.payload, frame)


class Membership:
    """See the module text. Uses the attributes that :class:`Node` sets up."""

    _config: MeshConfig
    _cipher: GroupCipher | None
    _state_register: StateRegister
    _lifecycle_lock: Any

    def _init_members(self, state_dir: Path) -> None:
        """Load the lists. The key of the last change wins over the config's."""
        config = self._config
        relay = config.role == "relay"
        self._state_dir = state_dir
        self._members: dict[str, MemberStore] = {
            g.id: MemberStore.for_config(state_dir, g.id, g.token)
            for g in (config.serve_groups if relay else (GroupConfig(config.group_id, config.token),))
        }
        if not relay and config.e2e_key is not None:
            newer = load_group_secrets(state_dir, config.group_id)
            if newer is not None and newer[1] is not None:
                self._config = dataclasses.replace(config, token=newer[0], e2e_key=newer[1])
            self._members[config.group_id].on_change(self._on_members_changed)
        self._identity: Identity | None = None  # set by enable_members
        self._removed: bool = False
        self._list_link: Link | None = None
        self._hub_lists = threading.Event()  #the hub answered: it knows device lists
        self._list_changed = threading.Condition()
        self._last_catch_up: float = -CATCH_UP_EVERY_S
        self._rekey_lock = threading.Lock()
        self._wanted: bool = False  # between start() and stop(), also while re-keying

    def _enable_members(self) -> None:
        """Take part in the list. Needs a group key: without one nothing proves a list."""
        if self._identity is not None or self._config.role == "relay" or self._config.e2e_key is None:
            return
        try:
            self._identity = Identity.load(self._state_dir)
        except (LogError, OSError) as exc:
            logger.warning("no device list: %s", exc)

    # -- what we know ------------------------------------------------------------------

    @property
    def removed(self) -> bool:
        """Whether this device was taken out of the group."""
        return self._removed

    @property
    def _log(self) -> MemberLog:
        return self._members[self._config.group_id].log

    def _check_removed(self) -> bool:
        if self._identity is not None:
            removed = self._log.removal_of(self._identity.sign.public) is not None
            if removed and not self._removed:  # once: the app may try start() again and again
                logger.warning("this device was removed from the group: not syncing. %s", JOIN_AGAIN)
            self._removed = removed
        return self._removed

    def _own_record(self) -> dict[str, Any] | None:
        """This device as an entry of the list; None when its id cannot be one."""
        if self._identity is None:
            return None
        cfg = self._config
        try:
            return parse_info(make_info(
                device_id=cfg.device_id, name=cfg.name, kind=cfg.kind or "other",
                role=ROLE_DEVICE, sign=self._identity.sign.public, box=self._identity.box.public,
            ))
        except PairingError:
            return None

    def _is_listed(self, log: MemberLog) -> bool:
        if self._identity is None:
            return False
        own = log.device_by_key(self._identity.sign.public)
        return own is not None and own["id"] == self._config.device_id

    def _is_our_log(self, log: MemberLog) -> bool:
        """For a device without a list yet: started by a holder of our key and token."""
        key = self._config.e2e_key
        return (
            key is not None
            and log.created_with(key)
            and log.token_hash == token_hash(self._config.token)
        )

    def list_devices(self) -> list[dict[str, Any]]:
        """Every known device: ``{"id", "name", "kind", "online", "listed", "self"}``.

        ``listed`` is false for a device with a manual config or an old build. It is cut
        off when the group's key changes, and must join again.
        """
        log, own_id = self._log, self._config.device_id
        out: dict[str, dict[str, Any]] = {
            d["id"]: {"id": d["id"], "name": d["name"], "kind": d["kind"], "online": False,
                      "listed": True, "self": d["id"] == own_id}
            for d in log.devices.values()
        }
        for d in self.status_snapshot()["devices"]:  # type: ignore[attr-defined]
            if d["id"] in log.removed and not d["online"]:
                continue
            item = out.setdefault(d["id"], {
                "id": d["id"], "name": d["name"], "kind": d["kind"], "online": False,
                "listed": False, "self": d["id"] == own_id,
            })
            item["online"] = bool(d["online"])
        return list(out.values())

    # -- talking to the hub ------------------------------------------------------------

    def _subscribe_list(self, link: Link) -> None:
        self._hub_lists.clear()
        self._list_link = link
        if self._identity is None:
            return
        log = self._log
        link.send_control(json.dumps(
            {"type": CONTROL_GROUP_SUB, "v": 1, "n": len(log), "head": log.head},
            separators=(",", ":"),
        ))

    def _send_to_hub(self, message: dict[str, Any]) -> None:
        # Not self._link: the hub's first answer can come before connect() has returned
        # and set it.
        link = self._list_link
        if link is None:
            raise LinkError("not connected to the hub")
        link.send_control(json.dumps(message, separators=(",", ":")))

    def _submit(self, entries: list[dict[str, str]]) -> None:
        """Offer a longer list to the hub (which tells everyone, us too)."""
        if self.is_hub:  # type: ignore[attr-defined]
            self._members[self._config.group_id].offer(entries, first=self._is_our_log)
        else:
            self._send_to_hub({"type": CONTROL_GROUP_LOG, "v": 1, "entries": entries})

    def _on_list_event(self, event: dict[str, Any]) -> None:
        """A device list message. Runs on the link's or the hub's thread: never waits."""
        if self._identity is None:
            return
        try:
            if event["type"] == CONTROL_GROUP_HELLO:
                self._add_asker(event)
                return
            self._hub_lists.set()
            theirs = ""
            if event["type"] == CONTROL_GROUP_LOG:
                entries = event.get("entries")
                if not isinstance(entries, list):
                    return
                self._members[self._config.group_id].offer(entries, first=self._is_our_log, from_hub=True)
                log = self._log
                if len(entries) >= len(log):
                    theirs = log.head
            else:
                log = self._log
                theirs = str(event.get("head", ""))
            if not len(log):
                own = self._own_record()
                if own is not None:  # the first device of a new build starts the list
                    cfg = self._config
                    self._submit([log.make_create(self._identity, own, cfg.token, cfg.e2e_key)])
            elif log.head != theirs:
                self._send_to_hub({"type": CONTROL_GROUP_LOG, "v": 1, "entries": log.entries})
            self._ask_to_be_listed()
        except LogError as exc:
            logger.warning("device list from the hub refused: %s", exc)
        except LinkError:
            pass
        finally:
            with self._list_changed:
                self._list_changed.notify_all()

    def _ask_to_be_listed(self) -> None:
        """A device with a manual config: a listed one adds it, on proof of the group key."""
        log, own, key = self._log, self._own_record(), self._config.e2e_key
        if (
            not len(log) or own is None or key is None or self._removed
            or own["id"] in log.devices
            or token_hash(self._config.token) != log.token_hash
        ):
            return
        info = json.dumps(own, sort_keys=True, separators=(",", ":"))
        proof = key_proof(key, self._config.group_id, _hello_text(info, log.head))
        hub = self._hub if self.is_hub else None  # type: ignore[attr-defined]
        if hub is not None:
            hub.ask_to_be_listed_local(info, proof)
        else:
            self._send_to_hub({"type": CONTROL_GROUP_HELLO, "v": 1, "info": info, "p": proof})

    def _add_asker(self, event: dict[str, Any]) -> None:
        log, info, proof = self._log, event.get("info"), event.get("p")
        key = self._config.e2e_key
        if (
            self._identity is None or key is None or not self._is_listed(log)
            or not isinstance(info, str) or not isinstance(proof, str)
        ):
            return
        wanted = key_proof(key, self._config.group_id, _hello_text(info, log.head))
        if not hmac.compare_digest(proof.encode("utf-8"), wanted.encode("ascii")):
            return
        try:
            record = parse_info(info)
        except PairingError:
            return
        if record["role"] != ROLE_DEVICE or record["id"] in log.devices:
            return
        add = log.make_add(self._identity, self._config.device_id, record)
        self._submit([*log.entries, add])

    # -- changing the list -------------------------------------------------------------

    def _need_list_hub(self) -> None:
        """A change must reach the hub that lets devices in."""
        if self.is_hub:  # type: ignore[attr-defined]
            if self._config.relay is not None:
                raise PairingError("the relay is not reachable: try again when it is")
        elif not self.connected:  # type: ignore[attr-defined]
            raise PairingError("not connected to the hub")
        elif not self._hub_lists.wait(3.0):
            raise PairingError("the hub is an older build without device lists: update it first")

    def _change_list(
        self,
        make: Callable[[Identity, MemberLog], dict[str, str]],
        done: Callable[[MemberLog], bool],
    ) -> None:
        """Add an entry and wait until the hub has it. Raises PairingError."""
        identity = self._identity
        if identity is None:
            raise PairingError("this device keeps no device list")
        self._need_list_hub()
        deadline = time.monotonic() + LIST_CHANGE_S
        while not done(self._log):
            if time.monotonic() > deadline:
                raise PairingError("the hub did not take the change: try again")
            log = self._log
            try:
                if not len(log):
                    own = self._own_record()
                    if own is None:
                        raise PairingError("this device's id cannot be in a device list")
                    entry = log.make_create(identity, own, self._config.token, self._config.e2e_key)
                elif not self._is_listed(log):
                    raise PairingError("this device is not in the device list itself")
                else:
                    entry = make(identity, log)
                self._submit([*log.entries, entry])
            except LogError as exc:
                raise PairingError(str(exc)) from exc
            except LinkError as exc:
                raise PairingError("not connected to the hub") from exc
            with self._list_changed:
                self._list_changed.wait_for(lambda: self._log is not log, timeout=2.0)

    def _add_to_list(self, record: dict[str, Any]) -> None:
        self._change_list(
            lambda identity, log: log.make_add(identity, self._config.device_id, record),
            lambda log: log.device_by_key(record["sign"]) is not None,
        )

    def revoke(self, device_id: str) -> list[str]:
        """Take a device out and give the others a new key.

        Returns the ids of known devices that cannot get the new key (not listed): they
        must join again. Raises :class:`meshcore.pairing.PairingError`.
        """
        if self._config.role == "relay" or self._identity is None:
            raise PairingError("this device cannot change the device list")
        if device_id == self._config.device_id:
            raise PairingError("that is this device: run it on another device of the group")
        if self._config.relay is not None and device_id == self._config.relay.device_id:
            raise PairingError("that is the relay: it cannot read clips. Stop its service instead")
        devices = {d["id"]: d for d in self.list_devices()}
        if device_id not in devices:
            raise PairingError("no such device")
        token, key = secrets.token_urlsafe(32), new_group_key()
        fresh = token_hash(token)
        self._change_list(
            lambda identity, log: log.make_remove(
                identity, self._config.device_id, device_id, token, key
            ),
            lambda log: fresh in log.tokens,
        )
        logger.info("device %s was removed from the group; the key was replaced", device_id)
        listed = self._log.devices
        return [i for i in devices if i != device_id and i not in listed]

    # -- when the list changed ---------------------------------------------------------

    def _on_members_changed(self, _old: MemberLog, new: MemberLog) -> None:
        """Our copy of the list changed: maybe we are out, maybe the key is new."""
        with self._list_changed:
            self._list_changed.notify_all()
        if self._identity is None:
            return
        if self._check_removed():
            threading.Thread(
                target=self._stop_services, name="meshcore-removed", daemon=True  # type: ignore[attr-defined]
            ).start()
            return
        if new.token_hash == token_hash(self._config.token):
            if self.is_hub:  # type: ignore[attr-defined]
                self._ask_to_be_listed()  # a member does this when the hub's answer is in
            return
        try:
            token, key = new.secrets_for(self._config.device_id, self._identity.box)
        except LogError as exc:
            logger.warning("the group has a new key, but not for this device (%s). %s", exc, JOIN_AGAIN)
            return
        if key is None:
            return
        save_group_secrets(self._state_dir, self._config.group_id, token, key)
        # As the hub, let the list go out to the others first.
        delay = HUB_REKEY_DELAY_S if self.is_hub else 0.1  # type: ignore[attr-defined]
        threading.Thread(
            target=self._rekey, args=(token, key, delay), name="meshcore-rekey", daemon=True
        ).start()

    def _rekey(self, token: str, key: str, delay: float) -> None:
        """Go on with the group's new token and key: a restart of the connections."""
        time.sleep(delay)
        with self._rekey_lock:
            if token_hash(token) != self._log.token_hash:
                return  # an even newer one is on its way
            wanted = self._wanted
            self._stop_services()  # type: ignore[attr-defined]
            self._config = dataclasses.replace(self._config, token=token, e2e_key=key)
            cipher = GroupCipher(key)
            self._cipher = cipher
            for name, entry in self._state_register.items():
                self._state_register.force_set(name, _encrypted_again(name, entry, cipher))
            for _attempt in range(5):
                with self._lifecycle_lock:
                    if not (wanted and self._wanted):
                        return
                    try:
                        self.start()  # type: ignore[attr-defined]
                        logger.info("the group's key was replaced; going on with the new one")
                        return
                    except Exception as exc:  # noqa: BLE001 - the port may still be taken
                        logger.warning("restart with the new key failed: %s", type(exc).__name__)
                time.sleep(1.0)

    # -- back after a change -----------------------------------------------------------

    def _refused(self, url: str) -> None:
        """A hub is there but does not take our token: it may have been replaced."""
        log = self._log
        if self._identity is None or not self._is_listed(log):
            return
        now = time.monotonic()
        if now - self._last_catch_up < CATCH_UP_EVERY_S:
            return
        self._last_catch_up = now
        threading.Thread(
            target=self._catch_up, args=(url, log), name="meshcore-catch-up", daemon=True
        ).start()

    def _catch_up(self, url: str, log: MemberLog) -> None:
        assert self._identity is not None
        group_id = self._config.group_id
        try:
            entries = catch_up(url, group_id, self._identity.sign, log.entries)
            if entries:
                self._members[group_id].offer(entries, from_hub=True)
        except LogError as exc:
            logger.warning("device list from the hub refused: %s", exc)
        except Exception as exc:  # noqa: BLE001 - an old build, or the hub went away
            logger.debug("catching up failed: %s", type(exc).__name__)
