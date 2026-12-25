"""B15: a publish on the event channel over a connection that is already gone.

Example: the hub's machine has left the network and nothing has told this device yet. The
send went into the socket buffer, ``publish()`` returned as if all was well, and the
payload was lost without a word. ``publish()`` now returns only when the hub has answered
on that connection after the payload, and raises otherwise.
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from meshcore.config import MeshConfig, RelayConfig
from meshcore.hub import HubServer
from meshcore.node import Node, NodeError

from .netdrop import hub_sockets, network_drop

TOKEN = "b15-event-publish-token"
WAIT = 1.5  # the link's connect timeout, and so the longest a publish waits


def wait_until(predicate, timeout: float = 6.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return bool(predicate())


@pytest.fixture()
def rig(tmp_path: Path):
    received: list[bytes] = []
    hub = HubServer(token=TOKEN, port=0, on_data=lambda _sender, data: received.append(data))
    hub.start()
    node = Node(
        MeshConfig(
            device_id="a",
            name="a",
            token=TOKEN,
            bind="127.0.0.1",
            port=0,
            relay=RelayConfig(f"127.0.0.1:{hub.port}"),
            connect_timeout=WAIT,
            state_dir=str(tmp_path),
        )
    )
    node.start()
    assert wait_until(lambda: node.hub_id == "relay" and node.connected)
    assert wait_until(lambda: "a" in hub.online_ids("default"))
    yield hub, node, received
    node.stop()
    hub.stop()


def test_a_published_payload_has_reached_the_hub_when_publish_returns(rig) -> None:
    _hub, node, received = rig
    node.publish(b"one")
    node.publish(b"two")
    assert wait_until(lambda: received == [b"one", b"two"], 1.0)


def test_publish_says_so_when_the_payload_cannot_arrive(rig) -> None:
    hub, node, received = rig
    with network_drop(hub_sockets(hub, "a")):
        assert node.connected  # nothing has told the link yet
        started = time.monotonic()
        with pytest.raises(NodeError):
            node.publish(b"lost")
        assert time.monotonic() - started < WAIT + 2.0
        assert received == []


def test_a_best_effort_publish_does_not_wait(rig) -> None:
    hub, node, _received = rig
    with network_drop(hub_sockets(hub, "a")):
        started = time.monotonic()
        node.publish(b"notice", confirm=False)
        assert time.monotonic() - started < WAIT / 2
