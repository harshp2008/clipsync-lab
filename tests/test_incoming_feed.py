"""The ``incoming`` feed on the control socket (docs/design/incoming-status-feed.md section 4,
test plan 12.2, F1 to F16).

The feed on its own with a fake clock first (order, states, timers, the snapshot), then real
daemons with fake clipboards on a real hub in this process (no network, no live daemon).
"""

from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path

import pytest

import clipsync.control as control
import clipsync.engine as engine_module
from clipsync.clipboard import FakeClipboard
from clipsync.config import DaemonConfig
from clipsync.daemon import ClipboardDaemon
from clipsync.incoming import (
    ENDED_KEEP_S,
    MAX_LISTED,
    IncomingFeed,
    entry_id,
)
from clipsync.protocol import ValidationError, image_payload, text_payload
from clipsync.rules import Rules
from clipsync.state_transport import MeshStateTransport
from clipsync.status import StatusFeed
from meshcore.config import MeshConfig, RelayConfig
from meshcore.coordination import StateVersion
from meshcore.messages import STATE_MAGIC
from meshcore.node import Node
from tests.ports import free_port
from tests.test_status_routing import KEY, TOKEN, Group, _drain

PNG = b"\x89PNG\r\n\x1a\n"


class Clock:
    def __init__(self) -> None:
        self.mono = 1000.0
        self.wall = 1_766_640_000.0

    def advance(self, seconds: float) -> None:
        self.mono += seconds
        self.wall += seconds


def _feed() -> tuple[IncomingFeed, list[dict], Clock]:
    clock = Clock()
    events: list[dict] = []
    feed = IncomingFeed(
        events.append,
        sender_info=lambda i: {"name": i.title(), "kind": "tablet", "color": 2},
        monotonic=lambda: clock.mono,
        wall_clock=lambda: clock.wall,
        session="s3ss10n0",
    )
    return feed, events, clock


def _v(wall_ms: int, counter: int = 0, author: str = "tablet-1") -> StateVersion:
    return StateVersion(wall_ms, counter, author)


def _states(events: list[dict], version: StateVersion) -> list[str]:
    return [e["state"] for e in events if e["id"] == entry_id(version)]


def _image(size: int, seed: int = 0) -> bytes:
    return PNG + os.urandom(size - len(PNG)) if seed == 0 else PNG + bytes([seed]) * (size - len(PNG))


# -- the feed on its own --------------------------------------------------------------


def test_f1_one_image_goes_through_every_state_under_one_id() -> None:
    feed, events, clock = _feed()
    v = _v(1766640000100)
    feed.coming(v, 8_392_012, "image/png", "sending")
    clock.advance(2)
    feed.coming(v, 8_392_012, "image/png", "forwarding")
    feed.writing(v, "image/png", 5_900_000)
    feed.arrived(v)
    assert _states(events, v) == ["sending", "forwarding", "writing", "arrived"]
    assert {e["id"] for e in events} == {"1766640000100.0.tablet-1"}
    first, writing, last = events[0], events[2], events[-1]
    assert first["from"] == {"id": "tablet-1", "name": "Tablet-1", "kind": "tablet", "color": 2}
    assert first["order"] == [1766640000100, 0] and first["kind"] == "image"
    assert first["size"] is None and writing["size"] == 5_900_000
    assert first["session"] == "s3ss10n0" and first["v"] == 1 and first["progress"] is None
    assert last["on_clipboard"] is True and last["written"] is True and last["deadline"] is None
    assert first["deadline"] == first["updated"] + int((30 + 8 * 8.392012) * 1000)


def test_f2_three_images_finishing_out_of_order_keep_their_order() -> None:
    feed, events, _ = _feed()
    versions = [_v(1766640000100), _v(1766640000400), _v(1766640000700)]
    for v in versions:
        feed.coming(v, 3_000_000, "image/png", "sending")
    for v in (versions[1], versions[0], versions[2]):
        feed.coming(v, 3_000_000, "image/png", "forwarding")
        feed.writing(v, "image/png", 2_000_000)
        feed.arrived(v)
        # A reader that sorts by order sees 1, 2, 3 at every step.
        listed = sorted(feed.snapshot(), key=lambda e: (e["order"], e["from"]["id"]))
        assert [e["id"] for e in listed] == [entry_id(x) for x in versions]
    for v in versions:
        assert _states(events, v) == ["sending", "forwarding", "writing", "arrived"]
    assert [e["order"][0] for e in events[:3]] == [v.wall_ms for v in versions]


def test_f3_a_big_image_on_a_slow_but_steady_link_does_not_time_out() -> None:
    feed, events, clock = _feed()
    v = _v(1766640000100)
    wire = 11_000_000
    feed.coming(v, wire, "image/png", "sending")
    sending = events[-1]
    clock.advance(100)  # 30 + 8 * 11 = 118 s allowed
    feed.tick()
    feed.coming(v, wire, "image/png", "forwarding")
    forwarding = events[-1]
    clock.advance(55)  # 15 + 4 * 11 = 59 s allowed
    feed.tick()
    feed.writing(v, "image/png", 5_999_000)
    feed.arrived(v)
    assert _states(events, v) == ["sending", "forwarding", "writing", "arrived"]
    assert sending["wire_bytes"] == wire
    assert sending["deadline"] - sending["updated"] == 118_000
    assert forwarding["deadline"] - forwarding["updated"] == 59_000


@pytest.mark.parametrize(
    "reason", ["superseded", "rejected", "too_large", "undecryptable", "invalid", "write_failed"]
)
def test_f4_a_failure_is_final(reason: str) -> None:
    feed, events, _ = _feed()
    v = _v(1766640000100)
    feed.coming(v, 1000, "image/png", "forwarding")
    feed.failed(v, reason)
    feed.writing(v, "image/png", 10)
    feed.arrived(v)
    feed.failed(v, "invalid")
    assert _states(events, v) == ["forwarding", "failed"]
    assert events[-1]["reason"] == reason and events[-1]["deadline"] is None


def test_f5_timed_out_then_a_late_frame_arrives_late() -> None:
    feed, events, clock = _feed()
    v = _v(1766640000100)
    feed.coming(v, 1_000_000, "image/png", "sending")
    clock.advance(37.9)
    feed.tick()
    assert _states(events, v) == ["sending"]
    clock.advance(0.2)  # 30 + 8 s per MB
    feed.tick()
    assert events[-1]["state"] == "timed_out" and events[-1]["reason"] == "no_frame"
    feed.coming(v, 1_000_000, "image/png", "sending")  # announced again: no change yet
    feed.coming(v, 1_000_000, "image/png", "forwarding")
    feed.writing(v, "image/png", 900_000)
    feed.arrived(v)
    assert _states(events, v) == ["sending", "timed_out", "forwarding", "writing", "arrived"]
    assert events[-1]["late"] is True
    assert all(e["late"] is False for e in events[:-1])


def test_f5_the_total_wait_is_capped_at_ten_minutes() -> None:
    feed, events, clock = _feed()
    v = _v(1766640000100)
    feed.coming(v, 200_000_000, "image/png", "sending")  # would be 30 + 1600 s
    clock.advance(600)
    feed.tick()
    assert events[-1]["state"] == "timed_out"


def test_f11_a_duplicate_of_an_arrived_clip_makes_no_event() -> None:
    feed, events, _ = _feed()
    v = _v(1766640000100)
    feed.writing(v, "text/plain", 5)
    feed.arrived(v)
    count = len(events)
    feed.coming(v, 100, "text/plain", "forwarding")
    feed.arrived(v, written=False)
    assert len(events) == count


def test_rule_1_a_state_never_goes_back_and_any_state_may_be_skipped() -> None:
    feed, events, _ = _feed()
    v = _v(1766640000100)
    feed.writing(v, "text/plain", 5)
    feed.coming(v, 100, "text/plain", "forwarding")
    feed.coming(v, 100, "text/plain", "sending")
    feed.arrived(v)
    assert _states(events, v) == ["writing", "arrived"]
    w = _v(1766640000200)
    feed.arrived(w)
    assert _states(events, w) == ["arrived"], "a short text goes straight to arrived"


def test_a_drop_for_an_unknown_clip_makes_no_entry() -> None:
    feed, events, _ = _feed()
    feed.failed(_v(1), "receive_off", create=False)
    assert events == [] and feed.snapshot() == []


def test_f12_the_snapshot_lists_entries_in_progress_and_recent_ended_ones() -> None:
    feed, _, clock = _feed()
    old = _v(1766640000100)
    feed.writing(old, "text/plain", 3)
    feed.arrived(old)
    going = _v(1766640000200)
    feed.coming(going, 5_000_000, "image/png", "forwarding")
    listed = {e["id"]: e for e in feed.snapshot()}
    assert set(listed) == {entry_id(old), entry_id(going)}
    assert "event" not in listed[entry_id(going)] and listed[entry_id(going)]["state"] == "forwarding"
    clock.advance(ENDED_KEEP_S + 1)
    assert [e["id"] for e in feed.snapshot()] == [entry_id(going)]
    for i in range(MAX_LISTED + 10):
        feed.arrived(_v(1766640001000 + i))
    listed = feed.snapshot()
    assert len(listed) == MAX_LISTED and listed[-1]["order"][0] == 1766640001000 + MAX_LISTED + 9


def test_f13_a_slow_reader_is_told_it_lagged_and_a_new_snapshot_is_consistent() -> None:
    status = StatusFeed()
    feed = IncomingFeed(status.publish, session="lagging1")
    sub = status.open(lambda: {"event": "snapshot", "incoming": feed.snapshot()})
    for i in range(300):
        feed.coming(_v(1766640000000 + i), 10, "image/png", "sending")
    first = sub.get(0)
    assert first["event"] == "lagged" and first["dropped"] == 300 - 256
    sub.close()
    again = status.open(lambda: {"event": "snapshot", "incoming": feed.snapshot()})
    ids = [e["id"] for e in again.initial["incoming"]]
    assert len(ids) == MAX_LISTED and ids[-1] == entry_id(_v(1766640000000 + 299))
    again.close()


# -- real daemons on a real hub ---------------------------------------------------------


@pytest.fixture()
def pair(tmp_path: Path):
    group = Group(tmp_path, names=("laptop", "phone"))
    try:
        group.ready()
        yield group
    finally:
        group.close()


@pytest.fixture()
def trio(tmp_path: Path):
    group = Group(tmp_path)
    try:
        group.ready()
        yield group
    finally:
        group.close()


def _incoming(sub) -> list[dict]:
    return [e for e in _drain(sub) if e["event"] == "incoming"]


def _collect(group: Group, sub, done, into: list[dict]) -> None:
    def check() -> bool:
        into.extend(_incoming(sub))
        return done(into)

    group.pump(check)


def _wait_coming_ready(group: Group) -> None:
    group.pump(lambda: all(n._hub_coming for n in group.nodes.values()))  # noqa: SLF001


def test_f1_an_image_over_the_hub_goes_through_every_state(pair: Group) -> None:
    _wait_coming_ready(pair)
    sub = pair.daemons["laptop"].open_subscription()
    assert sub.initial["features"] == {"incoming": 1}
    assert len(sub.initial["session"]) >= 8 and sub.initial["incoming"] == []
    pair.clips["phone"].set_payload(image_payload(_image(3_000_000), "image/png"))
    events: list[dict] = []
    _collect(pair, sub, lambda ev: any(e["state"] == "arrived" for e in ev), events)
    assert [e["state"] for e in events] == ["sending", "forwarding", "writing", "arrived"]
    assert len({e["id"] for e in events}) == 1
    version = pair.nodes["phone"].get_state_version("clipboard")
    assert events[0]["id"] == entry_id(version)
    assert events[0]["from"]["id"] == "phone" and events[0]["from"]["name"] == "Phone"
    assert events[0]["kind"] == "image" and events[0]["mime"] == "image/png"
    assert events[0]["wire_bytes"] == events[1]["wire_bytes"] > 3_000_000
    assert events[2]["size"] == 3_000_000 and events[-1]["written"] is True
    assert pair.clips["laptop"].payload.data[:8] == PNG
    sub.close()


def test_f3_the_wire_size_is_the_frame_on_the_wire(pair: Group) -> None:
    _wait_coming_ready(pair)
    sizes: list[int] = []
    link = pair.nodes["phone"]._link  # noqa: SLF001
    real = link.send
    link.send = lambda frame: (
        sizes.append(len(frame)) if bytes(frame).startswith(STATE_MAGIC) else None, real(frame)
    )[1]
    sub = pair.daemons["laptop"].open_subscription()
    pair.clips["phone"].set_payload(image_payload(_image(5_900_000), "image/png"))
    events: list[dict] = []
    _collect(pair, sub, lambda ev: any(e["state"] == "arrived" for e in ev), events)
    assert events[0]["wire_bytes"] == sizes[0] > 5_900_000
    sub.close()


def test_f4_write_failed_after_the_retries(pair: Group, monkeypatch) -> None:
    monkeypatch.setattr(engine_module, "WRITE_RETRY_S", (0.01, 0.01))
    _wait_coming_ready(pair)
    pair.clips["laptop"].fail_write = True
    sub = pair.daemons["laptop"].open_subscription()
    pair.copy("phone", "cannot be written")
    events: list[dict] = []
    _collect(pair, sub, lambda ev: any(e["state"] == "failed" for e in ev), events)
    assert [e["state"] for e in events][-2:] == ["writing", "failed"]
    assert events[-1]["reason"] == "write_failed"
    sub.close()


def test_f4_too_large_and_invalid(pair: Group, monkeypatch) -> None:
    _wait_coming_ready(pair)
    sub = pair.daemons["laptop"].open_subscription()
    for reason, error in (("too_large", engine_module.PayloadTooLarge("big")),
                          ("invalid", ValidationError("bad"))):
        def broken(_frame, error=error):
            raise error

        monkeypatch.setattr(engine_module, "decode_frame", broken)
        pair.copy("phone", f"for {reason}")
        events: list[dict] = []
        _collect(pair, sub, lambda ev: any(e["state"] == "failed" for e in ev), events)
        assert events[-1]["reason"] == reason
        monkeypatch.undo()
    sub.close()


def test_f4_rejected_and_undecryptable_come_from_the_mesh(pair: Group) -> None:
    daemon = pair.daemons["laptop"]
    v = _v(int(time.time() * 1000), 0, "phone")
    daemon._on_incoming({"event": "coming", "version": v, "wire_bytes": 9, "mime": None,  # noqa: SLF001
                         "phase": "sending"})
    daemon._on_incoming({"event": "dropped", "version": v, "reason": "rejected"})  # noqa: SLF001
    assert daemon.incoming.state_of(v) == "failed"
    assert daemon.incoming.snapshot()[-1]["reason"] == "rejected"


def test_f4_and_f6_two_senders_the_older_one_arriving_later_is_superseded(trio: Group) -> None:
    _wait_coming_ready(trio)
    held: list[bytes] = []
    link = trio.nodes["phone"]._link  # noqa: SLF001
    real = link.send
    link.send = lambda frame: held.append(bytes(frame)) if bytes(frame).startswith(STATE_MAGIC) else real(frame)
    sub = trio.daemons["laptop"].open_subscription()
    trio.copy("phone", "older, slow upload")
    trio.pump(lambda: bool(held))
    older = trio.nodes["phone"].get_state_version("clipboard")
    trio.copy("third", "newer, fast")
    events: list[dict] = []
    _collect(trio, sub, lambda ev: any(e["state"] == "arrived" for e in ev), events)
    newer = trio.nodes["third"].get_state_version("clipboard")
    assert newer > older
    real(held[0])  # the slow upload finally completes
    _collect(trio, sub, lambda ev: _states(ev, older)[-1:] == ["failed"], events)
    assert _states(events, older) == ["sending", "failed"]
    assert [e for e in events if e["id"] == entry_id(older)][-1]["reason"] == "superseded"
    assert _states(events, newer) == ["sending", "forwarding", "writing", "arrived"]
    # Interleaved by the total order [order, from.id], the older one first.
    listed = sorted(trio.daemons["laptop"].incoming.snapshot(), key=lambda e: (e["order"], e["from"]["id"]))
    assert [e["id"] for e in listed] == [entry_id(older), entry_id(newer)]
    assert trio.text("laptop") == "newer, fast"
    sub.close()


def _restart(group: Group, name: str) -> None:
    """A new daemon and node for ``name`` (same state dir and clipboard): clipsync restarted."""
    group.daemons[name].close()
    node = Node(
        MeshConfig(
            device_id=name, name=name.title(), group_id="g", token=TOKEN, e2e_key=KEY,
            relay=RelayConfig(address=f"127.0.0.1:{group.hub.port}"), bind="127.0.0.1",
            port=free_port(), heartbeat=0.2, debounce=0.2, state_dir=str(group.tmp / name),
        )
    )
    daemon = ClipboardDaemon(
        DaemonConfig(device_id=name, token=TOKEN, name=name.title()),
        clipboard=group.clips[name],
        transport=MeshStateTransport(node),
        rules=Rules(group.tmp / name / "clipsync-rules.json"),
    )
    daemon.connect()
    group.nodes[name], group.daemons[name] = node, daemon


def test_f7_clipsync_restarts_mid_transfer_and_the_replay_brings_the_same_id_back(pair: Group) -> None:
    _wait_coming_ready(pair)
    held: list[bytes] = []
    link = pair.nodes["phone"]._link  # noqa: SLF001
    real = link.send
    link.send = lambda frame: held.append(bytes(frame)) if bytes(frame).startswith(STATE_MAGIC) else real(frame)
    sub = pair.daemons["laptop"].open_subscription()
    old_session = sub.initial["session"]
    pair.clips["phone"].set_payload(image_payload(_image(1_000_000), "image/png"))
    events: list[dict] = []
    _collect(pair, sub, lambda ev: bool(ev), events)
    assert events[0]["state"] == "sending"
    sub.close()
    _restart(pair, "laptop")  # mid-transfer: the laptop's clipsync starts again
    real(held[0])
    pair.pump(lambda: pair.nodes["laptop"].connected)
    sub = pair.daemons["laptop"].open_subscription()
    assert sub.initial["session"] != old_session
    assert all(e["id"] != events[0]["id"] or e["state"] != "sending" for e in sub.initial["incoming"])
    again: list[dict] = list(sub.initial["incoming"])
    _collect(pair, sub, lambda ev: any(e.get("state") == "arrived" for e in ev), again)
    arrived = [e for e in again if e["state"] == "arrived"]
    assert arrived[-1]["id"] == events[0]["id"], "the same clip keeps its id across the restart"
    sub.close()


def test_f8_hub_restart_mid_transfer_continues_under_the_same_id(pair: Group) -> None:
    _wait_coming_ready(pair)
    held: list[bytes] = []
    link = pair.nodes["phone"]._link  # noqa: SLF001
    real = link.send
    link.send = lambda frame: held.append(bytes(frame)) if bytes(frame).startswith(STATE_MAGIC) else real(frame)
    sub = pair.daemons["laptop"].open_subscription()
    pair.copy("phone", "across a hub restart")
    events: list[dict] = []
    _collect(pair, sub, lambda ev: bool(ev), events)
    first_id = events[0]["id"]
    # The hub goes away before the frame reached it, and comes back on the same address.
    port = pair.hub.port
    pair.hub.stop()
    link.send = real  # the link reconnects in place: its resend must go out this time
    from meshcore.config import GroupConfig
    from meshcore.hub import HubServer
    from meshcore.status import KnownDevices

    pair.hub = HubServer(
        groups=(GroupConfig("g", TOKEN),), host="127.0.0.1", port=port,
        known_by_group={"g": KnownDevices(pair.tmp / "hub-known.json")},
        hub_role="relay", status_id="relay", status_name="TV box",
    )
    pair.hub.start()
    # The phone's new link resends its clip on reconnect (delivery acks).
    _collect(pair, sub, lambda ev: any(e["state"] == "arrived" for e in ev), events)
    assert {e["id"] for e in events} == {first_id}
    assert pair.text("laptop") == "across a hub restart"
    sub.close()


def test_f9_a_sender_that_does_not_announce_starts_at_forwarding(pair: Group) -> None:
    _wait_coming_ready(pair)
    link = pair.nodes["phone"]._link  # noqa: SLF001
    real = link.send_control
    link.send_control = lambda text: None if '"state_coming"' in text else real(text)
    sub = pair.daemons["laptop"].open_subscription()
    pair.copy("phone", "from an old phone")
    events: list[dict] = []
    _collect(pair, sub, lambda ev: any(e["state"] == "arrived" for e in ev), events)
    assert [e["state"] for e in events] == ["forwarding", "writing", "arrived"]
    sub.close()


def test_f10_receive_off_paused_and_own_clips_never_appear(pair: Group) -> None:
    _wait_coming_ready(pair)
    laptop = pair.daemons["laptop"]
    sub = laptop.open_subscription()
    laptop.rules.set_rule("receive", "phone", False)
    pair.copy("phone", "not listening to the phone")
    pair.settle(rounds=30)
    laptop.rules.set_rule("receive", "phone", True)
    laptop.rules.set_paused(True)
    pair.copy("phone", "while paused")
    pair.settle(rounds=30)
    laptop.rules.set_paused(False)
    pair.copy("laptop", "my own copy")
    pair.settle(rounds=30)
    assert _incoming(sub) == []
    assert laptop.incoming.snapshot() == []
    sub.close()


def test_f12_a_reader_that_connects_mid_transfer_sees_it_in_the_snapshot(pair: Group) -> None:
    _wait_coming_ready(pair)
    held: list[bytes] = []
    link = pair.nodes["phone"]._link  # noqa: SLF001
    real = link.send
    link.send = lambda frame: held.append(bytes(frame)) if bytes(frame).startswith(STATE_MAGIC) else real(frame)
    pair.clips["phone"].set_payload(image_payload(_image(500_000), "image/png"))
    pair.pump(lambda: bool(pair.daemons["laptop"].incoming.snapshot()))
    snapshot = pair.daemons["laptop"].status_snapshot()
    assert [e["state"] for e in snapshot["incoming"]] == ["sending"]
    real(held[0])


def test_f15_another_user_is_refused(tmp_path: Path, monkeypatch) -> None:
    path = tmp_path / "control.sock"
    server = control.ControlServer(path, lambda line: (0, "fine"))
    server.start()
    try:
        assert control.request("status", path) == (0, "fine")
        monkeypatch.setattr(control, "peer_uid", lambda conn: os.getuid() + 1)
        code, _message = control.request("status", path)
        assert code == control.EXIT_OTHER, "closed without an answer"
    finally:
        server.close()


def test_f15_peer_uid_reads_the_real_uid(tmp_path: Path) -> None:
    import socket as socket_module

    a, b = socket_module.socketpair(socket_module.AF_UNIX)
    with a, b:
        assert control.peer_uid(a) in (os.getuid(), None)


def test_f16_no_content_or_hash_in_the_feed_or_the_logs(pair: Group, caplog) -> None:
    caplog.set_level(logging.DEBUG)
    _wait_coming_ready(pair)
    sub = pair.daemons["laptop"].open_subscription()
    secret = "my bank password is hunter2-xyzzy"
    payload = text_payload(secret)
    pair.clips["phone"].set_payload(payload)
    events: list[dict] = []
    _collect(pair, sub, lambda ev: any(e["state"] == "arrived" for e in ev), events)
    blob = json.dumps(events) + json.dumps(pair.daemons["laptop"].status_snapshot())
    logs = "\n".join(r.getMessage() for r in caplog.records)
    for needle in (secret, "hunter2", payload.content_hash()):
        assert needle not in blob and needle not in logs
    sub.close()


def test_f14_the_snapshot_says_which_feed_version_the_daemon_speaks(pair: Group) -> None:
    snapshot = pair.daemons["laptop"].status_snapshot()
    assert snapshot["features"]["incoming"] == 1
    assert isinstance(snapshot["incoming"], list)
    # An old daemon simply has no "features": scripts/fake_incoming_feed.py serves one
    # (scenario old) for readers' own tests.


def test_the_hubs_own_device_gets_the_feed_too(tmp_path: Path) -> None:
    """The laptop is the hub (no relay): its feed shows the phone's upload from 'sending'."""
    from tests.acceptance.test_meshcore_hub import TOKEN as CLUSTER_TOKEN, build_cluster, stop_all

    cluster = build_cluster(
        [
            {"device_id": "laptop", "perm": 0, "extra": {"state_dir": str(tmp_path / "laptop")}},
            {"device_id": "phone", "perm": 1, "extra": {"state_dir": str(tmp_path / "phone")}},
        ]
    )
    clips, daemons = {}, {}
    try:
        for view in cluster.nodes:
            clips[view.device_id] = FakeClipboard()
            daemons[view.device_id] = ClipboardDaemon(
                DaemonConfig(device_id=view.device_id, token=CLUSTER_TOKEN, name=view.device_id),
                clipboard=clips[view.device_id],
                transport=MeshStateTransport(view.node),
                rules=Rules(tmp_path / view.device_id / "rules.json"),
            )
            daemons[view.device_id].connect()
        hub, member = cluster.nodes

        def pump(done) -> None:
            deadline = time.monotonic() + 15
            while not done():
                for d in daemons.values():
                    d.poll_once()
                assert time.monotonic() < deadline, "timed out"
                time.sleep(0.02)

        pump(lambda: hub.is_hub and member.node.connected and member.node._hub_coming)  # noqa: SLF001
        sub = daemons["laptop"].open_subscription()
        clips["phone"].set_payload(image_payload(_image(400_000), "image/png"))
        events: list[dict] = []

        def done() -> bool:
            events.extend(_incoming(sub))
            return any(e["state"] == "arrived" for e in events)

        pump(done)
        assert [e["state"] for e in events] == ["sending", "writing", "arrived"]
        sub.close()
    finally:
        for d in daemons.values():
            d.close()
        stop_all(cluster)


# -- scripts/fake_incoming_feed.py ----------------------------------------------------------


def _fake_feed(tmp_path: Path, scenario: str):
    import subprocess
    import sys

    path = tmp_path / "fake" / "control.sock"
    script = Path(__file__).resolve().parents[1] / "scripts" / "fake_incoming_feed.py"
    proc = subprocess.Popen(
        [sys.executable, "-I", str(script), "--socket", str(path), "--scenario", scenario],
        stdout=subprocess.PIPE, text=True,
    )
    assert proc.stdout is not None and "fake incoming feed" in proc.stdout.readline()
    return proc, path


def _read_stream(path: Path, count: int, timeout: float = 15.0) -> list[dict]:
    import socket as socket_module

    with socket_module.socket(socket_module.AF_UNIX) as conn:
        conn.settimeout(timeout)
        conn.connect(str(path))
        conn.sendall(b"subscribe\n")
        reader = conn.makefile("r")
        lines = []
        for text in reader:
            lines.append(json.loads(text))
            if len(lines) >= count:
                break
        return lines


def test_the_fake_feed_serves_three_images_out_of_order(tmp_path: Path) -> None:
    proc, path = _fake_feed(tmp_path, "three")
    try:
        assert oct(path.stat().st_mode & 0o777) == "0o600"
        lines = _read_stream(path, 1 + 3 + 9)
        assert lines[0]["features"] == {"incoming": 1}
        events = lines[1:]
        ids = [e["id"] for e in events[:3]]
        assert [e["order"] for e in events[:3]] == sorted(e["order"] for e in events[:3])
        arrived = [e["id"] for e in events if e["state"] == "arrived"]
        assert arrived == [ids[1], ids[0], ids[2]]
    finally:
        proc.terminate()
        proc.wait(5)


def test_the_fake_feed_old_daemon_and_restart(tmp_path: Path) -> None:
    proc, path = _fake_feed(tmp_path, "old")
    try:
        snapshot = _read_stream(path, 1)[0]
        assert "features" not in snapshot and "incoming" not in snapshot
    finally:
        proc.terminate()
        proc.wait(5)
    proc, path = _fake_feed(tmp_path, "restart")
    try:
        first = _read_stream(path, 3)  # snapshot, sending, forwarding, then EOF
        second = _read_stream(path, 4)
        assert first[0]["session"] != second[0]["session"]
        assert second[-1]["state"] == "arrived" and second[-1]["id"] == first[1]["id"]
    finally:
        proc.terminate()
        proc.wait(5)
