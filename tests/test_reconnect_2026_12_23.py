"""Bugs on the reconnect and delivery paths, found 2026-12-23 (B62 and on)."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from meshcore.config import MeshConfig, RelayConfig
from meshcore.hub import HubServer
from meshcore.link import Link, LinkError
from meshcore.node import Node

TOKEN = "reconnect-test-token"


def wait_until(predicate, timeout: float = 6.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return bool(predicate())


@pytest.fixture()
def hub():
    server = HubServer(token=TOKEN, port=0)
    server.start()
    yield server
    server.stop()


@pytest.fixture()
def member(tmp_path: Path):
    nodes: list[Node] = []

    def make(device_id: str, port: int, **overrides) -> Node:
        settings = dict(
            heartbeat=0.2,
            missed_pongs=1000,  # no failover
            probe_timeout=1.6,
            debounce=0.0,
            address_timeout=1.0,
        )
        settings.update(overrides)
        node = Node(
            MeshConfig(
                device_id=device_id,
                name=device_id,
                token=TOKEN,
                bind="127.0.0.1",
                port=0,
                relay=RelayConfig(f"127.0.0.1:{port}"),
                state_dir=str(tmp_path / device_id),
                **settings,
            )
        )
        nodes.append(node)
        node.start()
        return node

    yield make
    for node in nodes:
        node.stop()


def attached(hub: HubServer, node: Node) -> bool:
    return node.connected and node.device_id in {h.device_id for h in hub.roster()}


def test_b62_a_failed_connect_to_the_relay_is_tried_again(hub, member, monkeypatch) -> None:
    """The probe reached the relay, the link that followed did not (one lost packet)."""
    connect, failures = Link.connect, [LinkError("lost"), LinkError("lost")]

    def flaky(self: Link) -> None:
        if failures:
            raise failures.pop()
        connect(self)

    monkeypatch.setattr(Link, "connect", flaky)
    node = member("laptop", hub.port)
    assert not node.connected
    assert wait_until(lambda: attached(hub, node))
    assert node.hub_id == "relay"
