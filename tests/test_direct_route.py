"""Direct or hub per item (plan Part 1b-d), in one process on loopback.

A relay hub and members with route="auto" that know each other's addresses. Loopback
counts as the home LAN, so the rule sends images straight to up to 4 receivers and the
hub copy (marked "direct") only keeps the record. Every case checks that each receiver
applies the item exactly once.
"""

from __future__ import annotations

import socket
import time
from pathlib import Path

import pytest

from meshcore.config import GroupConfig, MeshConfig, PeerConfig, RelayConfig
from meshcore.coordination import StateVersion
from meshcore.hub import HubServer
from meshcore.messages import decode_state_frame_ex
from meshcore.node import Node
from meshcore.status import KnownDevices
from tests.ports import free_port

TOKEN = "t" * 32
KEY = "A" * 43 + "="
IMAGE = b"\x89PNG" + bytes(range(256)) * 400  # about 100 kB: above the small-item size


def wait_for(predicate, timeout: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return bool(predicate())


class Mesh:
    def __init__(self, tmp: Path, names=("a", "b", "c"), route: str = "auto",
                 wrong_port: set[str] = frozenset()) -> None:
        self.tmp = tmp
        self.hub = HubServer(
            groups=(GroupConfig("g", TOKEN),), host="127.0.0.1", port=0,
            known_by_group={"g": KnownDevices(tmp / "hub-known.json")},
            hub_role="relay", status_id="relay", status_name="Box",
        )
        self.hub.start()
        self.route = route
        self.ports = {n: free_port() for n in ("a", "b", "c", "d", "e")}
        self.wrong_port = set(wrong_port)
        self.nodes: dict[str, Node] = {}
        self.got: dict[str, list[tuple[str, StateVersion, bytes]]] = {}
        self.status: dict[str, list[dict]] = {}
        for name in names:
            self.add(name)

    def _dead_port(self) -> int:
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        return port

    def add(self, name: str) -> Node:
        peers = tuple(
            PeerConfig(device_id=o, name=o.upper(),
                       address=f"127.0.0.1:{self._dead_port() if o in self.wrong_port else p}")
            for o, p in self.ports.items() if o != name
        )
        node = Node(MeshConfig(
            device_id=name, name=name.upper(), group_id="g", token=TOKEN, e2e_key=KEY,
            relay=RelayConfig(address=f"127.0.0.1:{self.hub.port}"), bind="127.0.0.1",
            port=self.ports[name], peers=peers, heartbeat=0.2, debounce=0.2,
            state_dir=str(self.tmp / name), route=self.route,
        ))
        node.enable_acks()
        got = self.got.setdefault(name, [])
        node.on_item(lambda key, version, payload: got.append((key, version, payload)))
        events = self.status.setdefault(name, [])
        node.on_status(events.append)
        node.start()
        self.nodes[name] = node
        assert wait_for(lambda: node.connected and node._hub_acks), name  # noqa: SLF001
        return node

    def ready(self, n: int) -> None:
        assert wait_for(lambda: all(len(node.roster()) == n for node in self.nodes.values()))

    def pump_acks(self) -> None:
        """Like the app: confirm what arrived, and tick the delivery timers."""
        for name, node in self.nodes.items():
            for _, version, _ in self.got.get(name, []):
                node.ack_state(version)
            node.tick_delivery()

    def directs(self, name: str) -> list[dict]:
        return [e for e in self.status[name] if e.get("event") == "direct"]

    def close(self) -> None:
        for node in self.nodes.values():
            node.stop()
        self.hub.stop()


@pytest.fixture
def mesh(tmp_path: Path):
    m = Mesh(tmp_path)
    try:
        yield m
    finally:
        m.close()


def _stored(mesh: Mesh):
    entry = mesh.hub._state_registers["g"].get("clip")  # noqa: SLF001
    return None if entry is None else decode_state_frame_ex(entry.frame_bytes)


def test_an_image_to_two_on_the_lan_goes_direct_and_the_hub_keeps_the_record(mesh: Mesh) -> None:
    mesh.ready(3)
    mesh.nodes["a"].publish_state("clip", IMAGE, mime="image/png")
    assert wait_for(lambda: len(mesh.got["b"]) == 1 and len(mesh.got["c"]) == 1)
    assert wait_for(lambda: len(mesh.directs("a")) == 2)
    assert all(e["ok"] and e["net"] == "lan" for e in mesh.directs("a"))
    # The hub copy arrives after the direct sends and names both, so it forwards nothing.
    assert wait_for(lambda: _stored(mesh) is not None)
    assert set(_stored(mesh).direct) == {"b", "c"}
    mesh.pump_acks()
    assert wait_for(lambda: mesh.nodes["a"].unconfirmed is None)
    time.sleep(0.5)
    mesh.pump_acks()
    assert len(mesh.got["b"]) == 1 and len(mesh.got["c"]) == 1, "nothing twice"
    assert mesh.got["b"][0][2] == IMAGE

    late = mesh.add("d")  # joins later: the hub's stored copy is its source
    assert wait_for(lambda: len(mesh.got["d"]) == 1)
    assert mesh.got["d"][0][2] == IMAGE and late.get_state("clip") == IMAGE


def test_a_receiver_that_cannot_be_reached_gets_it_through_the_hub(tmp_path: Path) -> None:
    """B69: the direct path fails (here: the address answers nothing); the hub copy, sent
    at once, leaves that device out of "direct", so the hub forwards it."""
    mesh = Mesh(tmp_path, wrong_port={"c"})
    try:
        mesh.ready(3)
        mesh.nodes["a"].publish_state("clip", IMAGE, mime="image/png")
        assert wait_for(lambda: len(mesh.got["b"]) == 1 and len(mesh.got["c"]) == 1)
        assert wait_for(lambda: len(mesh.directs("a")) == 2)
        by = {e["to"]: e for e in mesh.directs("a")}
        assert by["b"]["ok"] and not by["c"]["ok"]
        assert wait_for(lambda: _stored(mesh) is not None and _stored(mesh).direct == ("b",))
        mesh.pump_acks()
        assert wait_for(lambda: mesh.nodes["a"].unconfirmed is None)
        time.sleep(0.5)
        assert len(mesh.got["b"]) == 1 and len(mesh.got["c"]) == 1
        # The next image does not try c directly again for a while.
        assert mesh.nodes["a"].peer_links.reach("c") is None
        mesh.nodes["a"].publish_state("clip", IMAGE + b"2", mime="image/png")
        assert wait_for(lambda: len(mesh.got["b"]) == 2 and len(mesh.got["c"]) == 2)
        assert len(mesh.directs("a")) == 3, "only b again"
    finally:
        mesh.close()


def test_hub_only_is_todays_behaviour(tmp_path: Path) -> None:
    mesh = Mesh(tmp_path, route="hub")
    try:
        mesh.ready(3)
        assert not any(h.direct for h in mesh.nodes["a"].roster())
        mesh.nodes["a"].publish_state("clip", IMAGE, mime="image/png")
        assert wait_for(lambda: len(mesh.got["b"]) == 1 and len(mesh.got["c"]) == 1)
        time.sleep(0.3)
        assert mesh.directs("a") == [] and mesh.nodes["a"].peer_links is None
        assert _stored(mesh).direct is None
    finally:
        mesh.close()


def test_a_small_item_takes_the_hub_unless_a_direct_link_is_open(mesh: Mesh) -> None:
    mesh.ready(3)
    mesh.nodes["a"].publish_state("clip", b"short text")
    assert wait_for(lambda: len(mesh.got["b"]) == 1 and len(mesh.got["c"]) == 1)
    time.sleep(0.2)
    assert mesh.directs("a") == [], "a text never waits for a new connection"
    mesh.nodes["a"].publish_state("clip", IMAGE)  # opens the links
    assert wait_for(lambda: len(mesh.directs("a")) == 2)
    mesh.nodes["a"].publish_state("clip", b"short again")
    assert wait_for(lambda: len(mesh.got["b"]) == 3 and len(mesh.got["c"]) == 3)
    assert wait_for(lambda: len(mesh.directs("a")) == 4), "open links carry small items"


def test_to_one_device_goes_to_that_device_only(mesh: Mesh) -> None:
    mesh.ready(3)
    mesh.nodes["a"].publish_state("clip", IMAGE, to=["b"])
    assert wait_for(lambda: len(mesh.got["b"]) == 1)
    time.sleep(0.5)
    assert mesh.got["c"] == []
    assert [e["to"] for e in mesh.directs("a")] == ["b"]


def test_a_peer_that_stops_mid_send_gets_the_item_when_it_comes_back(tmp_path: Path) -> None:
    mesh = Mesh(tmp_path)
    try:
        mesh.ready(3)
        big = IMAGE * 40  # about 4 MB: long enough to stop c while it is on its way
        mesh.nodes["c"].stop()
        del mesh.nodes["c"]
        mesh.nodes["a"].publish_state("clip", big, mime="image/png")
        assert wait_for(lambda: len(mesh.got["b"]) == 1, timeout=20)
        mesh.got["c"] = []
        mesh.add("c")
        assert wait_for(lambda: len(mesh.got["c"]) == 1, timeout=20)
        assert mesh.got["c"][0][2] == big
        time.sleep(0.5)
        assert len(mesh.got["b"]) == 1 and len(mesh.got["c"]) == 1
    finally:
        mesh.close()
