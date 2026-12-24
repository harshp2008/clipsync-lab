"""Bugs on the reconnect and delivery paths, found 2026-12-23 (B62 and on)."""

from __future__ import annotations

import socket
import threading
import time
from pathlib import Path

import pytest

import meshcore.hub as hub_module
from meshcore.config import MeshConfig, RelayConfig
from meshcore.coordination import StateVersion
from meshcore.delivery import RECONNECT, RETRANSMIT, DeliveryTracker
from meshcore.hub import HubServer
from meshcore.link import Link, LinkError
from meshcore.node import Node
from tests.netdrop import hub_sockets, network_drop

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


@pytest.mark.parametrize("clip_waiting", [False, True])
def test_b64_the_hub_notices_a_device_that_vanished(
    hub, member, monkeypatch, clip_waiting: bool
) -> None:
    """No close ever comes from a phone that left Wi-Fi range: it stayed "online"."""
    monkeypatch.setattr(hub_module, "DEAD_PEER_IDLE_S", 1)
    monkeypatch.setattr(hub_module, "DEAD_PEER_PROBE_S", 1)
    monkeypatch.setattr(hub_module, "DEAD_PEER_TIMEOUT_S", 3)
    laptop, phone = member("laptop", hub.port), member("phone", hub.port)
    assert wait_until(lambda: attached(hub, laptop) and attached(hub, phone))
    with network_drop(hub_sockets(hub, "phone")):
        if clip_waiting:
            laptop.publish_state("clipboard", b"for a phone that is gone")
        assert wait_until(
            lambda: {h.device_id for h in hub.roster()} == {"laptop"}, timeout=12.0
        )
    assert wait_until(lambda: attached(hub, phone), timeout=10.0)
    if clip_waiting:
        assert wait_until(lambda: phone.get_state("clipboard") == b"for a phone that is gone")


def test_b65_nothing_is_due_while_a_clip_is_still_uploading() -> None:
    now = [100.0]
    version = StateVersion(1, 0, "laptop")
    tracker = DeliveryTracker(clock=lambda: now[0])
    tracker.published(version, 0, b"frame")
    tracker.sent(version)
    for _ in range(60):  # a minute on a slow uplink
        now[0] += 1.0
        assert tracker.tick(uploading=True) is None
    now[0] += 1.0
    assert tracker.tick() is None  # it has just left: the usual 2 s start here
    now[0] += 1.9
    assert tracker.tick() is None
    now[0] += 0.2
    assert tracker.tick() == (RETRANSMIT, version, b"frame")
    tracker.sent(version)
    now[0] += 2.1
    assert tracker.tick() == (RECONNECT, version, b"frame")


class SlowUplink:
    """A TCP proxy that passes ``rate`` bytes a second on to the hub."""

    def __init__(self, target: int, rate: int) -> None:
        self._target, self._rate = target, rate
        self.uploaded = 0
        self._server = socket.socket()
        self._server.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 65536)
        self._server.bind(("127.0.0.1", 0))
        self._server.listen()
        self.port = self._server.getsockname()[1]
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self) -> None:
        while True:
            try:
                down, _ = self._server.accept()
            except OSError:
                return
            up = socket.create_connection(("127.0.0.1", self._target))
            for source, sink, rate in ((down, up, self._rate), (up, down, 0)):
                threading.Thread(target=self._pump, args=(source, sink, rate), daemon=True).start()

    def _pump(self, source: socket.socket, sink: socket.socket, rate: int) -> None:
        try:
            while chunk := source.recv(16384):
                sink.sendall(chunk)
                if rate:
                    self.uploaded += len(chunk)
                    time.sleep(len(chunk) / rate)
        except OSError:
            pass
        for sock in (source, sink):
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def close(self) -> None:
        self._server.close()


def test_b65_a_slow_upload_is_not_sent_twice(hub, member) -> None:
    uplink = SlowUplink(hub.port, rate=300_000)
    try:
        laptop, phone = member("laptop", uplink.port), member("phone", hub.port)
        for node in (laptop, phone):
            node.enable_acks()
            node._link.drop()  # attach again, with acks
        phone.on_clip(lambda key, version, payload: phone.ack_state(version))
        assert wait_until(lambda: laptop._hub_acks and phone._hub_acks)
        assert wait_until(lambda: attached(hub, laptop) and attached(hub, phone))
        before, size = uplink.uploaded, 1_500_000  # 5 s; the resend was due after 3.5 s
        laptop.publish_state("clipboard", b"x" * size)
        deadline = time.monotonic() + 30.0
        while laptop.unconfirmed is not None and time.monotonic() < deadline:
            laptop.tick_delivery()
            time.sleep(0.05)
        assert laptop.unconfirmed is None
        # A second copy would still be on its way now: wait until nothing moves.
        seen = -100_000
        while uplink.uploaded - seen > 20_000 and time.monotonic() < deadline:
            seen = uplink.uploaded
            time.sleep(0.5)
        assert uplink.uploaded - before < 1.3 * size
    finally:
        uplink.close()
