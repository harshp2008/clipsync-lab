"""Routing rules and pause: the rule store and the engine's use of it (Part B).

The hub and the three-node paths are in ``test_status_routing.py``.
"""

from __future__ import annotations

import os
import stat
from pathlib import Path

import pytest

from clipsync.clipboard import FakeClipboard
from clipsync.engine import SyncEngine
from clipsync.protocol import ClipMessage, encode_frame, text_payload
from clipsync.rules import MAX_RULES, Rules, RulesError
from clipsync.transport import InMemoryTransport, make_pair


# -- the store -------------------------------------------------------------------


def test_everything_is_allowed_by_default_and_a_new_device_too() -> None:
    rules = Rules()
    assert not rules.paused
    assert rules.send_allowed("never-seen") and rules.receive_allowed("never-seen")
    assert rules.snapshot() == {"paused": False, "send_to": {}, "receive_from": {}}


def test_each_rule_path_switches_one_device_in_one_direction() -> None:
    rules = Rules()
    assert rules.set_rule("send", "phone", False) is True
    assert rules.set_rule("send", "phone", False) is False  # already off
    assert not rules.send_allowed("phone") and rules.receive_allowed("phone")
    assert rules.send_allowed("tablet")
    assert rules.set_rule("receive", "tablet", False) is True
    assert not rules.receive_allowed("tablet") and rules.send_allowed("tablet")
    assert rules.set_rule("send", "phone", True) is True
    assert rules.send_allowed("phone")
    # Switching on goes back to the default: nothing is remembered for it.
    assert rules.snapshot()["send_to"] == {}


def test_invalid_changes_are_refused() -> None:
    rules = Rules()
    for args in [("sideways", "phone", False), ("send", "", False), ("send", "x" * 129, False),
                 ("send", "a\nb", False)]:
        with pytest.raises(RulesError):
            rules.set_rule(*args)
    for n in range(MAX_RULES):
        rules.set_rule("send", f"d{n}", False)
    with pytest.raises(RulesError):
        rules.set_rule("receive", "one-too-many", False)


def test_send_targets_is_none_until_a_known_device_is_off() -> None:
    rules = Rules()
    assert rules.send_targets(["phone", "tablet"]) is None
    rules.set_rule("send", "phone", False)
    assert rules.send_targets(["phone", "tablet"]) == ["tablet"]
    assert rules.send_targets(["tablet"]) is None, "a rule for a device that is not known changes nothing"
    rules.set_rule("send", "tablet", False)
    assert rules.send_targets(["phone", "tablet"]) == []
    assert rules.send_targets([]) is None


def test_pause_and_rules_survive_a_restart_in_a_private_file(tmp_path: Path) -> None:
    path = tmp_path / "state" / "clipsync-rules.json"
    rules = Rules(path)
    rules.set_rule("send", "phone", False)
    rules.set_rule("receive", "tablet", False)
    assert rules.set_paused(True) is True
    assert rules.set_paused(True) is False
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    again = Rules(path)
    assert again.paused and not again.send_allowed("phone") and not again.receive_allowed("tablet")
    assert again.receive_allowed("phone") and again.send_allowed("tablet")
    again.set_paused(False)
    assert not Rules(path).paused


def test_a_damaged_rules_file_means_the_defaults(tmp_path: Path) -> None:
    path = tmp_path / "rules.json"
    path.write_text("[[[")
    rules = Rules(path)
    assert not rules.paused and rules.send_allowed("x")
    path.write_text('{"paused": "yes", "send_to": {"a": "no", "b": false}}')
    rules = Rules(path)
    assert not rules.paused, "only a real true pauses"
    assert rules.send_allowed("a") and not rules.send_allowed("b")


def test_changes_are_announced_with_the_whole_state() -> None:
    rules = Rules()
    seen: list[dict] = []
    rules.add_listener(seen.append)
    rules.set_rule("send", "phone", False)
    rules.set_rule("send", "phone", False)  # no change, no event
    rules.set_paused(True)
    assert [e["event"] for e in seen] == ["rules", "rules"]
    assert seen[0]["changed"] == {"direction": "send", "device_id": "phone", "allowed": False}
    assert seen[0]["send_to"] == {"phone": False} and seen[0]["paused"] is False
    assert seen[1]["paused"] is True and "changed" not in seen[1]


# -- the engine -------------------------------------------------------------------


class Recording(InMemoryTransport):
    """An in-memory transport that takes and records ``to`` and ``mime`` like the mesh one."""

    accepts_meta = True

    def __init__(self) -> None:
        super().__init__()
        self.sent: list[tuple[bytes, list[str] | None, str | None]] = []

    def send(self, frame, *, to=None, mime=None):
        self.sent.append((bytes(frame), to, mime))


def _engine(rules: Rules, known=("phone", "tablet")):
    clip = FakeClipboard()
    transport = Recording()
    transport.connect()
    engine = SyncEngine("laptop", clip, transport, rules=rules, known_ids=lambda: list(known) + ["laptop"])
    return engine, clip, transport


def test_a_send_with_nothing_off_has_no_to_and_carries_the_mime() -> None:
    engine, clip, transport = _engine(Rules())
    clip.set_payload(text_payload("hello"))
    assert engine.poll_once().sent == 1
    assert [(to, mime) for _, to, mime in transport.sent] == [(None, "text/plain")]


def test_send_to_off_addresses_the_clip_to_the_others() -> None:
    rules = Rules()
    rules.set_rule("send", "phone", False)
    engine, clip, transport = _engine(rules)
    clip.set_payload(text_payload("hello"))
    engine.poll_once()
    assert [to for _, to, _ in transport.sent] == [["tablet"]], "never the sender itself, never phone"


def test_sending_off_for_every_known_device_sends_nothing_at_all() -> None:
    rules = Rules()
    rules.set_rule("send", "phone", False)
    rules.set_rule("send", "tablet", False)
    engine, clip, transport = _engine(rules)
    clip.set_payload(text_payload("hello"))
    stats = engine.poll_once()
    assert transport.sent == [] and stats.sent == 0 and stats.suppressed == 1
    assert engine.state_summary()["outbox"] == 0


def _incoming(origin: str, text: str, seq: int = 1) -> bytes:
    return encode_frame(ClipMessage(origin=origin, seq=seq, payload=text_payload(text)))


def test_receive_from_off_drops_that_sender_and_only_that_sender() -> None:
    rules = Rules()
    rules.set_rule("receive", "phone", False)
    clip = FakeClipboard()
    ours, theirs = make_pair()
    ours.connect(), theirs.connect()
    engine = SyncEngine("laptop", clip, ours, rules=rules)
    theirs.send(_incoming("phone", "from the phone"))
    stats = engine.poll_once()
    assert (stats.received, stats.dropped_rule, stats.applied) == (1, 1, 0)
    assert clip.payload is None
    theirs.send(_incoming("tablet", "from the tablet"))
    stats = engine.poll_once()
    assert (stats.dropped_rule, stats.applied) == (0, 1)
    assert clip.payload == text_payload("from the tablet")
    # Switching it back on lets the next one in (a dropped clip is gone, not queued).
    rules.set_rule("receive", "phone", True)
    theirs.send(_incoming("phone", "again", seq=2))
    assert engine.poll_once().applied == 1


def test_pause_sends_nothing_ignores_incoming_and_forgets_what_was_copied() -> None:
    rules = Rules()
    clip = FakeClipboard()
    ours, theirs = make_pair()
    ours.connect(), theirs.connect()
    engine = SyncEngine("laptop", clip, ours, rules=rules)
    rules.set_paused(True)

    clip.set_payload(text_payload("copied while paused"))
    stats = engine.poll_once()
    assert stats.sent == 0 and stats.suppressed == 1
    assert theirs.recv() == []

    theirs.send(_incoming("phone", "arrives while paused"))
    clip.set_payload(text_payload("copied while paused"))  # unchanged: nothing to see
    stats = engine.poll_once()
    assert (stats.received, stats.dropped_paused, stats.applied) == (1, 1, 0)
    assert clip.payload == text_payload("copied while paused")

    assert engine.send_now() == "paused"

    rules.set_paused(False)
    stats = engine.poll_once()
    assert stats.sent == 0, "what was copied during the pause is not sent when it ends"
    assert theirs.recv() == []
    clip.set_payload(text_payload("copied after"))
    assert engine.poll_once().sent == 1


def test_clear_outbox_drops_what_is_queued() -> None:
    clip = FakeClipboard()
    transport = InMemoryTransport()  # never connected: send fails, the clip stays queued
    engine = SyncEngine("laptop", clip, transport, rules=Rules())
    clip.set_payload(text_payload("queued"))
    engine.poll_once()
    assert engine.state_summary()["outbox"] == 1
    assert engine.clear_outbox() == 1
    assert engine.state_summary()["outbox"] == 0
