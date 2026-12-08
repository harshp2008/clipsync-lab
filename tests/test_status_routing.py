"""Status feed and routing over real hubs, in process (Parts A and B).

Three devices (laptop, phone-sim, a third) on one hub, with fake clipboards:

* ``send_to`` is enforced at the hub (the clip is addressed with ``to``; the hub forwards
  only to those, so the device that is off never even receives it);
* ``receive_from`` is enforced at the receiver, whatever the hub forwards;
* pause works both ways;
* a client that predates ``to`` and the status feed still works, and gets neither status
  messages nor clips addressed to others;
* the status feed tells each device about its own flows only, never content;
* the hub's roster keeps stable colours across a restart and across a change of hub.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from clipsync.clipboard import FakeClipboard
from clipsync.config import DaemonConfig
from clipsync.daemon import ClipboardDaemon
from clipsync.protocol import ClipMessage, encode_frame, text_payload
from clipsync.rules import Rules
from clipsync.state_transport import MeshStateTransport
from meshcore.config import GroupConfig, MeshConfig, RelayConfig
from meshcore.coordination import StateVersion
from meshcore.crypto import GroupCipher
from meshcore.hub import HubServer
from meshcore.link import Link
from meshcore.messages import (
    Hello,
    decode_state_frame_ex,
    encode_state_frame,
    encode_state_sync,
)
from meshcore.node import Node
from meshcore.status import PALETTE, KnownDevices, encode_status_sub
from tests.ports import free_port

TOKEN = "t" * 32
KEY = "A" * 43 + "="


class Group:
    """A relay hub and three devices with fake clipboards, all in this process."""

    def __init__(
        self,
        tmp_path: Path,
        names=("laptop", "phone", "third"),
        via: dict[str, int] | None = None,
        hub_port: int = 0,
    ) -> None:
        """``via`` gives a device another port to reach the hub through (a test proxy)."""
        self.tmp = tmp_path
        self.hub = HubServer(
            groups=(GroupConfig("g", TOKEN),),
            host="127.0.0.1",
            port=hub_port,
            known_by_group={"g": KnownDevices(tmp_path / "hub-known.json")},
            hub_role="relay",
            status_id="relay",
            status_name="TV box",
        )
        self.hub.start()
        self.names = list(names)
        self.nodes: dict[str, Node] = {}
        self.clips: dict[str, FakeClipboard] = {}
        self.daemons: dict[str, ClipboardDaemon] = {}
        self.dropped_rule: dict[str, int] = {n: 0 for n in names}
        self.dropped_paused: dict[str, int] = {n: 0 for n in names}
        kinds = {"laptop": "laptop", "phone": "phone"}
        for name in names:
            node = Node(
                MeshConfig(
                    device_id=name,
                    name=name.title(),
                    group_id="g",
                    token=TOKEN,
                    e2e_key=KEY,
                    kind=kinds.get(name),
                    relay=RelayConfig(address=f"127.0.0.1:{(via or {}).get(name, self.hub.port)}"),
                    bind="127.0.0.1",
                    port=free_port(),
                    heartbeat=0.2,
                    debounce=0.2,
                    state_dir=str(tmp_path / name),
                )
            )
            clip = FakeClipboard()
            daemon = ClipboardDaemon(
                DaemonConfig(device_id=name, token=TOKEN, name=name.title()),
                clipboard=clip,
                transport=MeshStateTransport(node),
                rules=Rules(tmp_path / name / "clipsync-rules.json"),
            )
            daemon.connect()
            self.nodes[name], self.clips[name], self.daemons[name] = node, clip, daemon

    def pump(self, done, timeout: float = 15.0) -> None:
        deadline = time.monotonic() + timeout
        while True:
            for name, daemon in self.daemons.items():
                stats = daemon.poll_once()
                self.dropped_rule[name] += stats.dropped_rule
                self.dropped_paused[name] += stats.dropped_paused
            if done():
                return
            assert time.monotonic() < deadline, "timed out"
            time.sleep(0.02)

    def settle(self, rounds: int = 15) -> None:
        for _ in range(rounds):
            self.pump(lambda: True)
            time.sleep(0.02)

    def ready(self) -> None:
        """Everybody attached and everybody knows everybody."""
        def done() -> bool:
            for name, daemon in self.daemons.items():
                if not self.nodes[name].connected:
                    return False
                if not set(self.names) - {name} <= set(daemon._known_ids()):  # noqa: SLF001
                    return False
                view = {d["id"]: d for d in daemon.status_snapshot()["devices"]}
                if not all(view.get(n, {}).get("online") for n in self.names):
                    return False
            return True

        self.pump(done)

    def copy(self, name: str, text: str) -> None:
        self.clips[name].set_payload(text_payload(text))

    def text(self, name: str) -> str | None:
        payload = self.clips[name].payload
        return payload.text if payload is not None else None

    def close(self) -> None:
        for daemon in self.daemons.values():
            daemon.close()
        self.hub.stop()


@pytest.fixture()
def group(tmp_path: Path):
    g = Group(tmp_path)
    try:
        g.ready()
        yield g
    finally:
        g.close()


# -- routing -------------------------------------------------------------------------


def test_send_to_off_is_enforced_at_the_hub(group: Group) -> None:
    phone_received = group.nodes["phone"].state_stats.received
    group.daemons["laptop"].handle_control("rules set send phone off")

    group.copy("laptop", "for the third only")
    group.pump(lambda: group.text("third") == "for the third only")
    group.settle()
    assert group.text("phone") is None
    assert group.nodes["phone"].state_stats.received == phone_received, (
        "the hub must not even forward it: the phone's own filter is not what stopped it"
    )

    group.daemons["laptop"].handle_control("rules set send phone on")
    group.copy("laptop", "for everyone again")
    group.pump(lambda: group.text("phone") == group.text("third") == "for everyone again")


def test_receive_from_off_is_enforced_by_the_receiver(group: Group) -> None:
    group.daemons["phone"].handle_control("rules set receive laptop off")
    received = group.nodes["phone"].state_stats.received

    group.copy("laptop", "phone does not want this")
    group.pump(lambda: group.text("third") == "phone does not want this")
    group.pump(lambda: group.dropped_rule["phone"] >= 1)
    assert group.nodes["phone"].state_stats.received > received, "the hub did forward it"
    assert group.text("phone") is None, "but the phone dropped it"

    # Only that direction and that device: the phone can still send to the laptop.
    group.copy("phone", "phone to laptop")
    group.pump(lambda: group.text("laptop") == "phone to laptop")


def test_pause_works_both_ways_and_what_was_copied_while_paused_is_never_sent(group: Group) -> None:
    group.daemons["laptop"].handle_control("pause on")
    laptop_published = group.nodes["laptop"].state_stats.published

    # Out: nothing leaves.
    group.copy("laptop", "copied while paused")
    group.settle()
    assert group.nodes["laptop"].state_stats.published == laptop_published
    assert group.text("phone") is None and group.text("third") is None

    # In: the others still sync with each other, the paused laptop ignores it.
    group.copy("phone", "from the phone")
    group.pump(lambda: group.text("third") == "from the phone")
    group.pump(lambda: group.dropped_paused["laptop"] >= 1)
    assert group.text("laptop") == "copied while paused"

    # Resuming does not send the clip copied while paused.
    group.daemons["laptop"].handle_control("pause off")
    group.settle()
    assert group.nodes["laptop"].state_stats.published == laptop_published
    group.copy("laptop", "after the pause")
    group.pump(lambda: group.text("phone") == group.text("third") == "after the pause")


def test_pause_survives_a_restart_of_the_daemon(tmp_path: Path) -> None:
    path = tmp_path / "clipsync-rules.json"
    first = ClipboardDaemon(
        DaemonConfig(device_id="laptop", token=TOKEN),
        clipboard=FakeClipboard(),
        transport=_Idle(),
        rules=Rules(path),
    )
    assert first.handle_control("pause on") == (0, "paused")
    second = ClipboardDaemon(
        DaemonConfig(device_id="laptop", token=TOKEN),
        clipboard=FakeClipboard(),
        transport=_Idle(),
        rules=Rules(path),
    )
    assert second.handle_control("pause status") == (0, "paused")
    assert second.handle_control("pause off") == (0, "running")
    assert Rules(path).paused is False


class _Idle:
    connected = False

    def connect(self) -> None:
        pass

    def close(self) -> None:
        pass

    def send(self, frame) -> None:
        pass

    def recv(self) -> list[bytes]:
        return []


# -- a client that predates "to" and the status feed ----------------------------------


def test_a_client_that_does_not_know_to_still_works(group: Group) -> None:
    frames: list[bytes] = []
    texts: list[dict] = []
    old = Link(
        f"ws://127.0.0.1:{group.hub.port}/",
        TOKEN,
        hello=Hello(device_id="oldphone", name="Old phone", group_id="g"),
        on_payload=lambda _sender, payload: frames.append(payload),
        on_status=texts.append,  # would be called if the hub sent it a status message
        reconnect=False,
    )
    old.connect()
    old.send_control(encode_state_sync())  # what the Android app sends; no status_sub
    try:
        group.pump(lambda: "oldphone" in group.daemons["laptop"]._known_ids())  # noqa: SLF001

        # 1. A clip for everybody (no "to") reaches it, as before.
        group.copy("laptop", "to everybody")
        group.pump(lambda: len(frames) >= 1 and group.text("phone") == "to everybody")
        assert decode_state_frame_ex(frames[-1]).to is None

        # 2. A clip addressed to others never reaches it: it could not filter by itself.
        group.daemons["laptop"].handle_control("rules set send oldphone off")
        seen = len(frames)
        group.copy("laptop", "not for the old phone")
        group.pump(lambda: group.text("third") == "not for the old phone")
        group.settle()
        assert len(frames) == seen
        held = dict(group.hub._state_registers["g"].items())["clipboard"].frame_bytes  # noqa: SLF001
        parsed = decode_state_frame_ex(held)
        assert parsed.to is not None and "oldphone" not in parsed.to

        # 3. What it sends, with no "to", goes to everybody and is applied.
        body = GroupCipher(KEY).encrypt(
            encode_frame(ClipMessage(origin="oldphone", seq=1, payload=text_payload("from the old phone")))
        )
        version = StateVersion(wall_ms=int(time.time() * 1000), counter=0, author="oldphone")
        old.send(encode_state_frame("clipboard", version, body))
        group.pump(lambda: all(group.text(n) == "from the old phone" for n in ("laptop", "phone", "third")))

        # 4. It never got a status message: it did not ask for them.
        assert texts == []
    finally:
        old.close()


def test_status_sub_before_hello_is_ignored_and_an_old_hub_would_ignore_it_too(tmp_path: Path) -> None:
    hub = HubServer(groups=(GroupConfig("g", TOKEN),), host="127.0.0.1", port=0)
    hub.start()
    events: list[dict] = []
    link = Link(f"ws://127.0.0.1:{hub.port}/", TOKEN, hello=None, on_status=events.append, reconnect=False)
    link.connect()
    try:
        link.send_control(encode_status_sub())  # no hello: the hub does not know who this is
        link.send_control('{"type":"some_future_message","v":9}')  # unknown types are ignored
        time.sleep(0.3)
        assert events == []
        assert link.connected
    finally:
        link.close()
        hub.stop()


# -- the status feed -------------------------------------------------------------------


def _drain(subscription) -> list[dict]:
    events = []
    while (event := subscription.get(0.0)) is not None:
        events.append(event)
    return events


def test_the_snapshot_lists_devices_with_colours_and_the_hub(group: Group) -> None:
    snapshot = group.daemons["laptop"].status_snapshot()
    assert snapshot["you"] == {"id": "laptop", "name": "Laptop", "kind": "laptop"}
    assert snapshot["connected"] is True and snapshot["paused"] is False
    assert snapshot["hub"] == {"id": "relay", "name": "TV box", "role": "relay", "self": False}
    devices = {d["id"]: d for d in snapshot["devices"]}
    assert set(devices) == {"laptop", "phone", "third"}
    assert all(d["online"] for d in devices.values())
    assert sorted(d["color"] for d in devices.values()) == [0, 1, 2], "distinct palette indexes"
    assert devices["laptop"]["self"] and not devices["phone"]["self"]
    assert devices["phone"]["kind"] == "phone" and devices["third"]["kind"] == "other"
    assert devices["phone"]["send"] and devices["phone"]["receive"]
    json.dumps(snapshot)
    for color in (d["color"] for d in devices.values()):
        assert PALETTE[color] not in ("blue", "green", "yellow", "grey")


def test_each_device_sees_only_its_own_flows_and_never_content(group: Group) -> None:
    subs = {name: group.daemons[name].open_subscription() for name in group.names}
    for sub in subs.values():
        assert sub.initial["event"] == "snapshot"
    group.daemons["laptop"].handle_control("rules set send third off")

    secret = "SECRET-CLIP-CONTENT-123"
    group.copy("laptop", secret)
    group.pump(lambda: group.text("phone") == secret)
    group.settle()

    events = {name: _drain(sub) for name, sub in subs.items()}
    flows = {name: [e for e in evs if e["event"] == "flow"] for name, evs in events.items()}

    # Both devices confirm what they apply, so the sender also hears when it arrived.
    assert len(flows["laptop"]) == 2
    out, arrived = flows["laptop"]
    assert (out["dir"], out["to"], out["mime"]) == ("out", ["phone"], "text/plain")
    assert out["bytes"] > 0 and out["time"] > 0 and out["confirms"] == ["phone"]
    assert (arrived["dir"], arrived["to"], arrived["clip"]) == ("arrived", ["phone"], out["clip"])

    assert len(flows["phone"]) == 1
    inn = flows["phone"][0]
    assert (inn["dir"], inn["from"], inn["mime"]) == ("in", "laptop", "text/plain")

    assert flows["third"] == [], "the third device is not involved: it is told nothing"
    for evs in events.values():
        assert secret not in json.dumps(evs)
    # The "rules" event is for the laptop only.
    assert any(e["event"] == "rules" for e in events["laptop"])
    assert not any(e["event"] == "rules" for e in events["phone"])
    for sub in subs.values():
        sub.close()


def test_a_device_that_joins_or_leaves_changes_the_roster_for_everyone(group: Group) -> None:
    sub = group.daemons["laptop"].open_subscription()
    _drain(sub)
    group.nodes["third"].stop()

    def third_offline() -> bool:
        events = [e for e in _drain(sub) if e["event"] == "roster"]
        for e in events:
            third = next(d for d in e["devices"] if d["id"] == "third")
            if not third["online"]:
                return True
        return False

    group.pump(third_offline)
    snapshot = group.daemons["laptop"].status_snapshot()
    third = next(d for d in snapshot["devices"] if d["id"] == "third")
    assert third["online"] is False and third["color"] in range(6), "it keeps its slot and colour"
    assert third["last_seen"] > 0
    sub.close()


def test_the_hub_event_tells_when_the_hub_or_the_connection_changes(group: Group) -> None:
    sub = group.daemons["laptop"].open_subscription()
    _drain(sub)
    group.hub.stop()  # the box goes away: the connection drops, then a device takes over
    seen: list[dict] = []

    def changed() -> bool:
        seen.extend(e for e in _drain(sub) if e["event"] == "hub")
        return any(e["hub"] is None or e["hub"]["role"] == "device-hub" for e in seen)

    group.pump(changed)
    assert all(e["v"] == 1 and isinstance(e["connected"], bool) and e["time"] > 0 for e in seen)
    assert group.daemons["laptop"].status_snapshot()["hub"] != {
        "id": "relay", "name": "TV box", "role": "relay", "self": False
    }
    sub.close()


# -- a device that is the hub -----------------------------------------------------------


def test_a_device_hub_reports_its_own_flows_through_on_status(tmp_path: Path) -> None:
    hub_events: list[dict] = []
    hub = HubServer(
        token=TOKEN,
        host="127.0.0.1",
        port=0,
        device_id="laptop",
        name="Laptop",
        group_id="g",
        kind="laptop",
        hub_role="device-hub",
        on_status=hub_events.append,
    )
    hub.start()
    hub.observe_self()  # what Node does when it becomes the hub
    phone_events: list[dict] = []
    phone = Link(
        f"ws://127.0.0.1:{hub.port}/", TOKEN,
        hello=Hello(device_id="phone", name="Phone", group_id="g", kind="phone"),
        on_status=phone_events.append, reconnect=False,
    )
    third = Link(
        f"ws://127.0.0.1:{hub.port}/", TOKEN,
        hello=Hello(device_id="third", name="Third", group_id="g"), reconnect=False,
    )
    try:
        for link in (phone, third):
            link.connect()
            link.send_control(encode_state_sync())
        phone.send_control(encode_status_sub())

        def wait(pred) -> None:
            deadline = time.monotonic() + 10
            while not pred():
                assert time.monotonic() < deadline, "timed out"
                time.sleep(0.02)

        wait(lambda: any(e["event"] == "roster" and len(e["devices"]) == 3 for e in phone_events))
        roster = next(e for e in hub_events if e["event"] == "roster" and len(e["devices"]) == 3)
        assert roster["hub"] == {"id": "laptop", "name": "Laptop", "role": "device-hub"}
        assert roster["you"] == "laptop"
        assert {d["id"]: d["online"] for d in roster["devices"]} == {"laptop": True, "phone": True, "third": True}

        def frame(author: str, n: int, **kw) -> bytes:
            return encode_state_frame(
                "clipboard", StateVersion(wall_ms=int(time.time() * 1000) + n, counter=0, author=author),
                b"x" * 5, mime="text/plain", **kw,
            )

        # phone -> laptop (the hub device is addressed): the hub device sees an "in".
        phone.send(frame("phone", 1, to=["laptop"]))
        wait(lambda: any(e["event"] == "flow" for e in hub_events))
        flow_in = next(e for e in hub_events if e["event"] == "flow")
        assert (flow_in["dir"], flow_in["from"], flow_in["mime"], flow_in["bytes"]) == ("in", "phone", "text/plain", 5)
        wait(lambda: any(e["event"] == "flow" and e["dir"] == "out" for e in phone_events))
        assert next(e for e in phone_events if e["event"] == "flow")["to"] == ["laptop"]

        # phone -> third only: the hub device is not involved and is told nothing.
        before = len([e for e in hub_events if e["event"] == "flow"])
        phone.send(frame("phone", 2, to=["third"]))
        wait(lambda: len([e for e in phone_events if e["event"] == "flow"]) >= 2)
        assert len([e for e in hub_events if e["event"] == "flow"]) == before

        # laptop (the hub device) -> phone: an "out" for the hub device, an "in" for the phone.
        own = frame("laptop", 3, to=["phone"])
        hub.submit_local_state(
            "clipboard", StateVersion(wall_ms=int(time.time() * 1000) + 3, counter=0, author="laptop"),
            b"x" * 5, own, group_id="g",
        )
        wait(lambda: any(e["event"] == "flow" and e["dir"] == "out" for e in hub_events))
        assert next(e for e in hub_events if e["event"] == "flow" and e["dir"] == "out")["to"] == ["phone"]
        wait(lambda: any(e["event"] == "flow" and e["dir"] == "in" for e in phone_events))
    finally:
        phone.close(), third.close()
        hub.stop()


# -- the roster is remembered ----------------------------------------------------------------


def test_colours_are_the_same_after_the_hub_restarts(tmp_path: Path) -> None:
    path = tmp_path / "known.json"

    def run_hub() -> dict[str, int]:
        hub = HubServer(
            groups=(GroupConfig("g", TOKEN),), host="127.0.0.1", port=0,
            known_by_group={"g": KnownDevices(path)}, hub_role="relay", status_id="relay",
        )
        hub.start()
        links = []
        try:
            for name in ("laptop", "phone", "third"):
                link = Link(f"ws://127.0.0.1:{hub.port}/", TOKEN,
                            hello=Hello(device_id=name, name=name.title(), group_id="g"), reconnect=False)
                link.connect()
                links.append(link)
            deadline = time.monotonic() + 10
            while len(hub.status_view("g")["devices"]) < 3 or not all(
                d["online"] for d in hub.status_view("g")["devices"]
            ):
                assert time.monotonic() < deadline
                time.sleep(0.02)
            return {d["id"]: d["color"] for d in hub.status_view("g")["devices"]}
        finally:
            for link in links:
                link.close()
            hub.stop()

    first = run_hub()
    assert sorted(first.values()) == [0, 1, 2]
    assert run_hub() == first


def test_a_member_remembers_the_roster_so_a_new_hub_keeps_the_colours(group: Group) -> None:
    hub_colours = {d["id"]: d["color"] for d in group.hub.status_view("g")["devices"]}
    cache = group.nodes["phone"].known_devices
    assert {d.id: d.color for d in cache.entries()} == hub_colours
    # The cache is on disk: a hub started from it hands out the same colours.
    seeded = KnownDevices(group.tmp / "phone" / "known_devices.g.json")
    assert {d.id: d.color for d in seeded.entries()} == hub_colours
    seeded.observe("newcomer", "Newcomer", None)
    assert seeded.get("newcomer").color not in hub_colours.values()
