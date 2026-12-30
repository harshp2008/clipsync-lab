"""Routing rules and the global pause (docs/design/status-protocol.md, "Rules").

Per device, two switches, both on by default: ``send_to[id]`` (this device sends its
clips to that one) and ``receive_from[id]`` (this device accepts clips from that one). A
device that is not listed is allowed, so a new device starts allowed. One more switch,
``paused``, stops everything: nothing is sent and everything incoming is ignored.

They live in a small JSON file in the state directory (mode 0600, replaced atomically),
not in config.toml, so a UI can change them while the daemon runs and they survive a
restart. No clip content is ever stored here, only device ids and booleans.

Stdlib only.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
import threading
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

logger = logging.getLogger("clipsync.rules")

__all__ = ["DIRECTIONS", "MAX_RULES", "RULES_FILE", "Rules", "RulesError"]

RULES_FILE = "clipsync-rules.json"
DIRECTIONS = ("send", "receive")
MAX_RULES = 256
_MAX_ID = 128


class RulesError(ValueError):
    """A rule change that is not valid (bad direction or id, too many rules)."""


class Rules:
    """Thread-safe rule set with optional persistence and change notification."""

    def __init__(self, path: Path | str | None = None) -> None:
        self._path = Path(path) if path is not None else None
        self._lock = threading.RLock()
        self._send_to: dict[str, bool] = {}
        self._receive_from: dict[str, bool] = {}
        self._paused = False
        self._listeners: list[Callable[[dict[str, Any]], None]] = []
        self._load()

    # -- reading -----------------------------------------------------------------

    @property
    def paused(self) -> bool:
        """True while the global pause is on."""
        with self._lock:
            return self._paused

    def send_allowed(self, device_id: str) -> bool:
        """True if clips may be sent to this device."""
        with self._lock:
            return self._send_to.get(device_id, True)

    def receive_allowed(self, device_id: str) -> bool:
        """True if clips from this device may be applied."""
        with self._lock:
            return self._receive_from.get(device_id, True)

    def send_targets(self, known_ids: Iterable[str]) -> list[str] | None:
        """Ids to put in a clip's ``to``; ``None`` means "no restriction, send to all".

        With every known device allowed there is nothing to restrict, so the clip carries no
        ``to`` and also reaches a device first seen after it was sent. As soon as one known
        device is switched off, the clip is addressed to the known devices that are on.
        """
        with self._lock:
            known = list(dict.fromkeys(known_ids))
            if all(self._send_to.get(i, True) for i in known):
                return None
            return [i for i in known if self._send_to.get(i, True)]

    def snapshot(self) -> dict[str, Any]:
        """The rules as a JSON-ready dict (for ``rules get`` and the status feed)."""
        with self._lock:
            return {
                "paused": self._paused,
                "send_to": dict(self._send_to),
                "receive_from": dict(self._receive_from),
            }

    # -- changing ----------------------------------------------------------------

    def add_listener(self, callback: Callable[[dict[str, Any]], None]) -> None:
        """``callback(event)`` after every change, with ``event["event"] == "rules"``."""
        self._listeners.append(callback)

    def set_rule(self, direction: str, device_id: str, allowed: bool) -> bool:
        """Switch one device on or off in one direction. Returns True if it changed."""
        if direction not in DIRECTIONS:
            raise RulesError(f"direction must be one of {DIRECTIONS}")
        if not isinstance(device_id, str) or not (1 <= len(device_id) <= _MAX_ID):
            raise RulesError("device id must be 1 to 128 characters")
        if any(ch in device_id for ch in "\r\n\x00"):
            raise RulesError("device id has a control character")
        table_name = "_send_to" if direction == "send" else "_receive_from"
        with self._lock:
            table: dict[str, bool] = getattr(self, table_name)
            was = table.get(device_id, True)
            if allowed:
                table.pop(device_id, None)  # back to the default: nothing to remember
            else:
                if device_id not in table and len(self._send_to) + len(self._receive_from) >= MAX_RULES:
                    raise RulesError(f"at most {MAX_RULES} rules")
                table[device_id] = False
            changed = was != allowed
            if changed:
                self._save()
            snapshot = self.snapshot()
        if changed:
            self._notify(snapshot, direction=direction, device_id=device_id, allowed=allowed)
        return changed

    def set_paused(self, paused: bool) -> bool:
        """Turn the global pause on or off. Returns True if it changed."""
        with self._lock:
            changed = self._paused != paused
            self._paused = paused
            if changed:
                self._save()
            snapshot = self.snapshot()
        if changed:
            self._notify(snapshot)
        return changed

    # -- internals ---------------------------------------------------------------

    def _notify(self, snapshot: Mapping[str, Any], **change: Any) -> None:
        event = {"event": "rules", "v": 1, **snapshot}
        if change:
            event["changed"] = change
        for listener in list(self._listeners):
            try:
                listener(event)
            except Exception:
                logger.debug("rules listener failed", exc_info=True)

    def _load(self) -> None:
        if self._path is None:
            return
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except (OSError, ValueError) as exc:
            logger.warning("rules file %s is unreadable (%s); using the defaults", self._path, type(exc).__name__)
            return
        if not isinstance(data, Mapping):
            return
        self._paused = data.get("paused") is True
        for name, table in (("send_to", self._send_to), ("receive_from", self._receive_from)):
            raw = data.get(name)
            if isinstance(raw, Mapping):
                for device_id, allowed in raw.items():
                    if (
                        isinstance(device_id, str)
                        and 1 <= len(device_id) <= _MAX_ID
                        and allowed is False
                        and len(self._send_to) + len(self._receive_from) < MAX_RULES
                    ):
                        table[device_id] = False

    def _save(self) -> None:
        if self._path is None:
            return
        payload = json.dumps(
            {"v": 1, **self.snapshot()}, sort_keys=True, separators=(",", ":")
        )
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
            logger.warning("cannot save the rules to %s: %s", self._path, type(exc).__name__)
