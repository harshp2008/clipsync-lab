"""B53 and B58: how a member checks the hub it is attached to.

B58: it opened a new connection to the hub at every heartbeat, all day.
B53: after a short network drop it stayed on the old connection, where TCP waited about as
long again as the drop had lasted before it sent the clip held at the hub.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest

import meshcore.link as link_module
from meshcore.config import MeshConfig, RelayConfig
from meshcore.hub import HubServer
from meshcore.node import Node
from tests.netdrop import hub_sockets, network_drop

TOKEN = "link-check-test-token"


def wait_until(predicate, timeout: float = 6.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return bool(predicate())


class CountingHub(HubServer):
    """Counts every connection that gets as far as "connection open"."""

    opened = 0

    async def _handler(self, ws, *args):
        self.opened += 1
        await super()._handler(ws, *args)


@pytest.fixture()
def hub():
    server = CountingHub(token=TOKEN, port=0)
    server.start()
    yield server
    server.stop()


@pytest.fixture()
def member(hub, tmp_path: Path):
    nodes: list[Node] = []

    def make(device_id: str, **overrides) -> Node:
        settings = dict(
            heartbeat=0.5,
            missed_pongs=1000,  # no failover unless a test asks for one
            probe_timeout=1.6,
            debounce=0.0,
            address_timeout=0.5,
        )
        settings.update(overrides)
        node = Node(
            MeshConfig(
                device_id=device_id,
                name=device_id,
                token=TOKEN,
                bind="127.0.0.1",
                port=0,
                relay=RelayConfig(f"127.0.0.1:{hub.port}"),
                state_dir=str(tmp_path / device_id),
                **settings,
            )
        )
        nodes.append(node)
        node.start()
        assert wait_until(lambda: node.connected and node.hub_id == "relay")
        assert wait_until(lambda: device_id in {h.device_id for h in hub.roster()})
        return node

    yield make
    for node in nodes:
        node.stop()


def test_b58_a_healthy_link_is_checked_without_new_connections(hub, member) -> None:
    node = member("laptop", heartbeat=0.05)
    assert hub.opened <= 2  # the first election's probe, then the link
    before = hub.opened
    time.sleep(1.5)  # 30 heartbeats
    assert hub.opened == before
    assert node.connected and node.hub_id == "relay"


def test_b53_a_clip_held_during_a_drop_arrives_as_soon_as_the_network_is_back(
    hub, member
) -> None:
    laptop, phone = member("laptop"), member("phone")
    arrived = threading.Event()
    laptop.on_state(lambda key, author, payload: arrived.set())

    with network_drop(hub_sockets(hub, "laptop")):
        phone.publish_state("clipboard", b"copied while the laptop had no network")
        # TCP sends again after 0.2, 0.6, 1.4, 3.0 and then only 6.2 s.
        time.sleep(3.5)
        assert not arrived.is_set()
    returned = time.monotonic()
    assert arrived.wait(10.0)
    waited = time.monotonic() - returned
    assert waited < 2.0, f"the clip came {waited:.1f} s after the network was back"
    assert laptop.get_state("clipboard") == b"copied while the laptop had no network"


def test_a_busy_hub_is_not_mistaken_for_a_dead_connection(hub, member) -> None:
    """No pong, but the hub's machine still acknowledges: the connection stays, so a large
    frame that delays the pong is never cut off."""
    laptop = member("laptop", heartbeat=60.0)
    link, ws = laptop._link, laptop._link._ws
    hub._loop.call_soon_threadsafe(time.sleep, 2.5)
    time.sleep(0.1)
    assert link.alive(1.6) is False
    time.sleep(0.3)
    assert link.connected and link._ws is ws
    assert wait_until(lambda: link.alive(1.6))


def test_unknown_tcp_state_never_drops_the_connection(hub, member, monkeypatch) -> None:
    monkeypatch.setattr(link_module, "tcp_quiet_s", lambda ws: None)
    laptop = member("laptop", heartbeat=60.0)
    link, ws = laptop._link, laptop._link._ws
    with network_drop(hub_sockets(hub, "laptop")):
        assert link.alive(1.6) is False
    assert link.connected and link._ws is ws


def test_a_hub_that_vanishes_is_still_replaced(hub, member) -> None:
    laptop = member("laptop", heartbeat=0.2, missed_pongs=2)
    with network_drop(hub_sockets(hub, "laptop")):
        assert wait_until(lambda: laptop.is_hub, timeout=15.0)


def test_alive_is_false_without_a_connection(hub, member) -> None:
    laptop = member("laptop", heartbeat=60.0)
    link = laptop._link
    assert link.alive(1.0) is True
    link.close()
    assert link.alive(1.0) is False
