"""Plan Part 1a, the library cut (2026-12-31): generic wire names and the channels.

* Delivery acks version 2 speak ``held`` / ``ack`` / ``item``; a link that asks for
  version 1 (the Android app, older laptops) still gets ``clip_held`` / ``clip_ack``.
* ``state_channel`` and ``event_channel`` (coordination-v2 section 2): an event reaches
  each addressed device once, waits at the hub for one that is offline, and expires.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from meshcore.config import GroupConfig, MeshConfig, RelayConfig
from meshcore.coordination import StateVersion
from meshcore.delivery import (
    decode_ack,
    encode_ack_sub,
    encode_item_ack,
    encode_item_held,
)
from meshcore.hub import HubServer
from meshcore.link import Link
from meshcore.messages import (
    CHANNEL_EVENT,
    Hello,
    decode_control,
    decode_state_frame_ex,
    encode_state_frame,
    encode_state_sync,
)
from meshcore.node import Node
from meshcore.status import KnownDevices, decode_status, encode_status_flow
from tests.ports import free_port

TOKEN = "t" * 32
KEY = "A" * 43 + "="
V = StateVersion(wall_ms=1000, counter=2, author="laptop")


def wait_for(predicate, timeout: float = 8.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return bool(predicate())


# -- wire names -------------------------------------------------------------------------


def test_version_2_names_are_generic_and_version_1_names_stay() -> None:
    held2 = json.loads(encode_item_held(V, ["phone"]))
    held1 = json.loads(encode_item_held(V, ["phone"], v=1))
    ack2 = json.loads(encode_item_ack(V, "phone"))
    ack1 = json.loads(encode_item_ack(V, "phone", v=1))
    assert (held2["type"], held2["v"], held1["type"], held1["v"]) == ("held", 2, "clip_held", 1)
    assert (ack2["type"], ack1["type"]) == ("ack", "clip_ack")
    assert held2["id"] == held1["id"] == [1000, 2, "laptop"]
    for msg in (held2, held1, ack2, ack1):
        kind, payload = decode_control(msg)
        event = decode_ack(kind, payload)
        assert event is not None and event["id"] == V
    with pytest.raises(ValueError):
        encode_ack_sub(3)


def test_flow_events_carry_the_id_as_item_and_as_clip() -> None:
    text = encode_status_flow(direction="out", peers=["phone"], mime="text/plain", nbytes=3,
                              now_ms=1, item=[1, 0, "a"], confirms=["phone"])
    data = json.loads(text)
    assert data["item"] == data["clip"] == [1, 0, "a"]
    event = decode_status("status_flow", data)
    assert event["item"] == event["clip"] == [1, 0, "a"]
    old = dict(data)
    old.pop("item")  # a hub from before the cut sends only "clip"
    assert decode_status("status_flow", old)["item"] == [1, 0, "a"]


def test_event_frames_round_trip_and_state_frames_are_unchanged() -> None:
    state = encode_state_frame("k", V, b"x")
    assert b'"ch"' not in state, "a state frame is byte for byte what it was"
    event = decode_state_frame_ex(
        encode_state_frame("k", V, b"x", channel=CHANNEL_EVENT, ttl=30, to=["phone"])
    )
    assert event.is_event and event.ttl == 30 and event.to == ("phone",)
    assert not decode_state_frame_ex(state).is_event
    for bad in ({"channel": CHANNEL_EVENT}, {"channel": CHANNEL_EVENT, "ttl": 0},
                {"channel": "queue", "ttl": 5}, {"ttl": 5}):
        with pytest.raises(ValueError):
            encode_state_frame("k", V, b"x", **bad)


# -- a relay hub and members ------------------------------------------------------------


class Relay:
    def __init__(self, tmp_path: Path) -> None:
        self.tmp = tmp_path
        self.hub = HubServer(
            groups=(GroupConfig("g", TOKEN),), host="127.0.0.1", port=0,
            known_by_group={"g": KnownDevices(tmp_path / "hub-known.json")},
            hub_role="relay", status_id="relay", status_name="Box",
        )
        self.hub.start()
        self.nodes: dict[str, Node] = {}
        self.events: dict[str, list[tuple[str, str, bytes]]] = {}

    def add(self, name: str, *, acks: bool = False) -> Node:
        node = Node(MeshConfig(
            device_id=name, name=name.title(), group_id="g", token=TOKEN, e2e_key=KEY,
            relay=RelayConfig(address=f"127.0.0.1:{self.hub.port}"), bind="127.0.0.1",
            port=free_port(), heartbeat=0.2, debounce=0.2, state_dir=str(self.tmp / name),
        ))
        if acks:
            node.enable_acks()
        got = self.events.setdefault(name, [])
        node.on_event(lambda ch, author, payload: got.append((ch, author, payload)))
        node.start()
        self.nodes[name] = node
        assert wait_for(lambda: node.connected), f"{name} did not connect"
        return node

    def close(self) -> None:
        for node in self.nodes.values():
            node.stop()
        self.hub.stop()


@pytest.fixture
def relay(tmp_path: Path):
    r = Relay(tmp_path)
    try:
        yield r
    finally:
        r.close()


def test_a_new_member_agrees_ack_version_2_and_confirms_with_the_new_name(relay: Relay) -> None:
    laptop = relay.add("laptop", acks=True)
    phone = relay.add("phone", acks=True)
    sent: list[str] = []
    link = phone._link  # noqa: SLF001
    send = link.send_control
    link.send_control = lambda text: (sent.append(text), send(text))[1]
    got: list[StateVersion] = []
    phone.on_item(lambda key, version, payload: got.append(version))
    assert wait_for(lambda: laptop._hub_acks and phone._hub_acks)  # noqa: SLF001
    assert laptop._hub_ack_version == 2  # noqa: SLF001
    laptop.publish_state("clip", b"hello")
    assert wait_for(lambda: got)
    phone.ack_state(got[0])
    assert wait_for(lambda: laptop.unconfirmed is None)
    assert any('"type":"ack"' in t and '"v":2' in t for t in sent)


def test_a_version_1_link_gets_the_old_names(relay: Relay) -> None:
    laptop = relay.add("laptop", acks=True)
    controls: list[dict] = []
    raw: list[str] = []
    old = Link(
        f"ws://127.0.0.1:{relay.hub.port}/", TOKEN,
        hello=Hello(device_id="app", name="App", group_id="g"),
        on_payload=lambda _s, _p: None, on_ack=controls.append,
    )
    old.connect()
    try:
        old.send_control(encode_ack_sub(1))
        old.send_control(encode_state_sync())
        assert wait_for(lambda: any(c["event"] == "ready" for c in controls))
        assert [c["v"] for c in controls if c["event"] == "ready"] == [1]
        # The app confirms a clip from the laptop with the old name; the laptop hears it.
        assert wait_for(lambda: laptop._hub_acks)  # noqa: SLF001
        laptop.publish_state("clip", b"to the app")
        version = laptop.get_state_version("clip")
        old.send_control(json.dumps({"type": "clip_ack", "v": 1, "id": [
            version.wall_ms, version.counter, version.author]}))
        assert wait_for(lambda: laptop.unconfirmed is None)
        # The app's own clip: the hub answers it in version 1 names.
        frame = encode_state_frame("clip", StateVersion(int(time.time() * 1000), 0, "app"), b"x")
        texts: list[str] = []
        hub_queue_texts = relay.hub._ack_version_by_ws  # noqa: SLF001
        assert 1 in hub_queue_texts.values() and 2 in hub_queue_texts.values()
        old.send(frame)
        assert wait_for(lambda: any(c["event"] == "held" for c in controls))
    finally:
        old.close()


def test_an_event_reaches_online_devices_once_and_waits_for_an_offline_one(relay: Relay) -> None:
    laptop = relay.add("laptop")
    phone = relay.add("phone")
    tablet = relay.add("tablet")
    assert wait_for(lambda: len(relay.hub.roster("g")) == 3)
    tablet.stop()
    del relay.nodes["tablet"]
    assert wait_for(lambda: len(relay.hub.roster("g")) == 2)

    channel = laptop.event_channel("notes", ttl=60)
    got_phone: list[tuple[str, bytes]] = []
    phone.event_channel("notes").on_receive(lambda a, p: got_phone.append((a, p)))
    channel.publish(b"first")
    channel.publish(b"second")
    assert wait_for(lambda: len(got_phone) == 2)
    assert got_phone == [("laptop", b"first"), ("laptop", b"second")]
    assert relay.hub.outbox_size("g") == {"tablet": 2}
    assert laptop.get_state("notes") is None, "an event is never a stored value"

    back = relay.add("tablet")
    assert wait_for(lambda: len(relay.events["tablet"]) == 2)
    assert [p for _, _, p in relay.events["tablet"]] == [b"first", b"second"]
    assert relay.hub.outbox_size("g") == {}
    time.sleep(0.5)
    assert len(got_phone) == 2 and len(relay.events["tablet"]) == 2, "nothing twice"
    assert back.connected


def test_an_event_expires_at_the_hub(relay: Relay) -> None:
    laptop = relay.add("laptop")
    phone = relay.add("phone")
    phone.stop()
    del relay.nodes["phone"]
    assert wait_for(lambda: len(relay.hub.roster("g")) == 1)
    laptop.publish_event("notes", b"short", ttl=1)
    assert wait_for(lambda: relay.hub.outbox_size("g") == {"phone": 1})
    time.sleep(1.2)
    assert relay.hub.outbox_size("g") == {}
    relay.add("phone")
    time.sleep(0.5)
    assert relay.events["phone"] == []


def test_an_event_to_one_device_reaches_only_that_device(relay: Relay) -> None:
    laptop = relay.add("laptop")
    relay.add("phone")
    relay.add("tablet")
    assert wait_for(lambda: len(relay.hub.roster("g")) == 3)
    laptop.publish_event("notes", b"only the phone", to=["phone"])
    assert wait_for(lambda: relay.events["phone"])
    time.sleep(0.3)
    assert relay.events["tablet"] == [] and relay.hub.outbox_size("g") == {}


def test_an_event_sent_without_a_hub_goes_on_the_next_connection(tmp_path: Path) -> None:
    port = free_port()
    sender = Node(MeshConfig(
        device_id="laptop", name="Laptop", group_id="g", token=TOKEN, e2e_key=KEY,
        relay=RelayConfig(address=f"127.0.0.1:{port}"), bind="127.0.0.1", port=free_port(),
        heartbeat=0.2, debounce=0.2, state_dir=str(tmp_path / "laptop"), reconnect_delay=0.2,
    ))
    sender.start()
    relay = None
    try:
        sender.publish_event("notes", b"while alone", ttl=60)
        relay = Relay.__new__(Relay)
        relay.tmp = tmp_path
        relay.hub = HubServer(
            groups=(GroupConfig("g", TOKEN),), host="127.0.0.1", port=port,
            known_by_group={"g": KnownDevices(tmp_path / "hub-known.json")},
            hub_role="relay", status_id="relay", status_name="Box",
        )
        relay.hub.start()
        relay.nodes, relay.events = {}, {}
        relay.add("phone")
        assert wait_for(lambda: sender.connected, timeout=15)
        assert wait_for(lambda: relay.events["phone"] == [("notes", "laptop", b"while alone")])
    finally:
        sender.stop()
        if relay is not None:
            relay.close()


def test_the_hub_device_itself_gets_and_sends_events(tmp_path: Path) -> None:
    """A member hub (no relay): the hub's own node is a receiver and a sender too."""
    ports = [free_port(), free_port()]
    nodes = []
    events: dict[str, list] = {"a": [], "b": []}
    for i, name in enumerate(("a", "b")):
        other = 1 - i
        from meshcore.config import PeerConfig
        node = Node(MeshConfig(
            device_id=name, name=name.upper(), group_id="default", token=TOKEN, e2e_key=KEY,
            bind="127.0.0.1", port=ports[i], heartbeat=0.2, debounce=0.2,
            state_dir=str(tmp_path / name),
            peers=(PeerConfig(device_id=("a", "b")[other], name="X",
                              address=f"127.0.0.1:{ports[other]}"),),
        ))
        node.on_event(lambda ch, author, payload, n=name: events[n].append(payload))
        nodes.append(node)
    for node in nodes:
        node.start()
    try:
        assert wait_for(lambda: all(n.connected for n in nodes) and nodes[0].hub_id == nodes[1].hub_id,
                        timeout=15)
        for node in nodes:
            node.publish_event("notes", f"from {node.device_id}".encode())
        assert wait_for(lambda: events == {"a": [b"from b"], "b": [b"from a"]})
    finally:
        for node in nodes:
            node.stop()
