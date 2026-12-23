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


def test_b63_a_reconnect_does_not_upload_clips_of_other_devices(hub, member) -> None:
    """The hub takes a clip only from its author, so that upload was always thrown away."""
    laptop, phone = member("laptop", hub.port), member("phone", hub.port)
    assert wait_until(lambda: attached(hub, laptop) and attached(hub, phone))
    phone.publish_state("clipboard", b"from the phone")
    assert wait_until(lambda: laptop.get_state("clipboard") == b"from the phone")

    counted: list[str] = []
    hub._on_state_stat = lambda name, count: counted.append(name)
    old = laptop._link._ws
    laptop._link.drop()
    assert wait_until(lambda: laptop._link._ws not in (None, old) and attached(hub, laptop))
    laptop.publish_state("clipboard", b"from the laptop")  # goes out after any re-upload
    assert wait_until(lambda: phone.get_state("clipboard") == b"from the laptop")
    assert "rejected_invalid" not in counted


def test_b63_the_own_clip_is_still_sent_again_after_a_reconnect(member) -> None:
    first = HubServer(token=TOKEN, port=0)
    first.start()
    port = first.port
    laptop = member("laptop", port)
    assert wait_until(lambda: attached(first, laptop))
    laptop.publish_state("clipboard", b"mine")
    first.stop()
    second = HubServer(token=TOKEN, port=port)  # restarted: it remembers nothing
    second.start()
    try:
        phone = member("phone", port)
        assert wait_until(lambda: phone.get_state("clipboard") == b"mine")
    finally:
        second.stop()
