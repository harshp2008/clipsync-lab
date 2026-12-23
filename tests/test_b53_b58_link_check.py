"""B58: a member opened a new connection to the hub it is attached to at every heartbeat,
all day, only to check that the hub is there."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from meshcore.config import MeshConfig, RelayConfig
from meshcore.hub import HubServer
from meshcore.node import Node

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


def test_alive_is_false_without_a_connection(hub, member) -> None:
    laptop = member("laptop", heartbeat=60.0)
    link = laptop._link
    assert link.alive(1.0) is True
    link.close()
    assert link.alive(1.0) is False
