"""Delivery acknowledgements (docs/design/delivery-acks.md): the retry state on its own,
then real hubs and daemons with fake clipboards, in process.

Lost clip, half-open connection (dropped without a close), lost confirmation, older peer,
older hub, superseded clip, a device that comes back, and a device that is the hub.
"""

from __future__ import annotations

import socket
import threading
from pathlib import Path

import pytest

from clipsync.clipboard import FakeClipboard
from clipsync.config import DaemonConfig
from clipsync.daemon import ClipboardDaemon
from clipsync.protocol import text_payload
from clipsync.rules import Rules
from clipsync.state_transport import MeshStateTransport
from meshcore.coordination import StateVersion
from meshcore.delivery import (
    RECONNECT,
    RETRANSMIT,
    DeliveryTracker,
    clip_id,
    decode_ack,
    encode_ack_sub,
    parse_clip_id,
)
from meshcore.link import Link
from meshcore.messages import STATE_MAGIC, Hello, encode_state_sync
from tests.acceptance.test_meshcore_hub import build_cluster, stop_all, wait_until
from tests.ports import free_port
from tests.test_status_routing import TOKEN, Group, _drain

RETRY_S = 0.4


# -- the retry state on its own ---------------------------------------------------


class Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


V1 = StateVersion(1000, 0, "me")
V2 = StateVersion(2000, 0, "me")


def _tracker() -> tuple[DeliveryTracker, Clock]:
    clock = Clock()
    return DeliveryTracker(clock=clock, retry_after=2.0, ttl=600.0), clock


def test_one_resend_then_a_reconnect_only_when_the_hub_is_silent() -> None:
    tracker, clock = _tracker()
    tracker.published(V1, 100, "frame")
    tracker.sent(V1)
    clock.now += 1.9
    assert tracker.tick() is None
    clock.now += 0.2
    assert tracker.tick() == (RETRANSMIT, V1, "frame")
    tracker.sent(V1)
    clock.now += 3
    assert tracker.tick() == (RECONNECT, V1, "frame")
    tracker.connected()
    tracker.sent(V1)
    clock.now += 3
    assert tracker.tick() is None, "once each: after that only a reconnect resends it"
    assert tracker.pending == V1


def test_a_hub_that_answers_is_not_reconnected() -> None:
    tracker, clock = _tracker()
    tracker.published(V1, 0)
    tracker.sent(V1)
    clock.now += 3
    assert tracker.tick() is not None
    tracker.sent(V1)
    tracker.held(V1, ["phone"])
    clock.now += 3
    assert tracker.tick() is None


def test_everybody_confirmed_or_nobody_to_confirm_ends_it() -> None:
    tracker, _ = _tracker()
    tracker.published(V1, 0)
    tracker.held(V1, ["phone", "third"])
    tracker.acked(V1, "phone")
    assert tracker.pending == V1
    tracker.acked(V1, "third")
    assert tracker.pending is None

    tracker.published(V2, 0)
    tracker.acked(V2, "phone")  # a confirmation that beat the hub's list
    tracker.held(V2, ["phone"])
    assert tracker.pending is None

    tracker.published(V2, 0)
    tracker.held(V2, [])
    assert tracker.pending is None


def test_a_newer_clip_and_the_ttl_end_it() -> None:
    tracker, clock = _tracker()
    tracker.published(V1, 0)
    tracker.superseded(StateVersion(500, 0, "other"))
    assert tracker.pending == V1, "an older clip supersedes nothing"
    tracker.superseded(StateVersion(1500, 0, "other"))
    assert tracker.pending is None

    tracker.published(V1, 0)
    tracker.published(V2, 0)
    tracker.held(V1, [])
    assert tracker.pending == V2, "a late answer about the old clip changes nothing"
    tracker.sent(V2)
    clock.now += 600
    assert tracker.tick() is None and tracker.pending is None


def test_a_large_clip_waits_longer() -> None:
    tracker, clock = _tracker()
    tracker.published(V1, 8_000_000)
    tracker.sent(V1)
    clock.now += 9.5
    assert tracker.tick() is None
    clock.now += 1
    assert tracker.tick() is not None


def test_ids_and_messages() -> None:
    assert parse_clip_id(clip_id(V1)) == V1
    assert parse_clip_id([1, 2]) is None and parse_clip_id([True, 0, "a"]) is None
    assert decode_ack("clip_ack", {"v": 3, "id": clip_id(V1), "from": "x"}) is None
    assert decode_ack("clip_ack", {"v": 1, "id": clip_id(V1)}) is None, "no sender"
    assert '"v":2' in encode_ack_sub(), "version 2 since the library cut (plan Part 1a)"


# -- real hubs -----------------------------------------------------------------------


class Proxy:
    """TCP between one device and the hub, to break the connection without closing it."""

    def __init__(self, target: int) -> None:
        self.port = free_port()
        self._target = target
        self._server = socket.create_server(("127.0.0.1", self.port))
        self._pairs: list[tuple[socket.socket, socket.socket, threading.Event]] = []
        self.refuse = False
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self) -> None:
        while True:
            try:
                down, _ = self._server.accept()
            except OSError:
                return
            if self.refuse:
                down.close()
                continue
            up = socket.create_connection(("127.0.0.1", self._target))
            dead = threading.Event()
            self._pairs.append((down, up, dead))
            for source, sink in ((down, up), (up, down)):
                threading.Thread(target=self._pump, args=(source, sink, dead), daemon=True).start()

    @staticmethod
    def _pump(source: socket.socket, sink: socket.socket, dead: threading.Event) -> None:
        try:
            while chunk := source.recv(65536):
                if not dead.is_set():
                    sink.sendall(chunk)
        except OSError:
            pass
        if not dead.is_set():
            _shut(sink)

    def go_half_open(self) -> None:
        """Existing connections stay open and carry nothing; new ones work."""
        for *_, dead in self._pairs:
            dead.set()

    def cut(self) -> None:
        """Close everything and refuse new connections (the device is offline)."""
        self.refuse = True
        for down, up, _ in self._pairs:
            _shut(down)
            _shut(up)

    def close(self) -> None:
        _shut(self._server)
        self.cut()


def _shut(sock: socket.socket) -> None:
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass
    sock.close()


def _fast(group: Group) -> None:
    for node in group.nodes.values():
        node._delivery = DeliveryTracker(retry_after=RETRY_S)  # noqa: SLF001


def _writes(group: Group, name: str) -> list[str]:
    return [p.text for p in group.clips[name].writes]


@pytest.fixture()
def pair(tmp_path: Path):
    group = Group(tmp_path, names=("laptop", "phone"))
    try:
        group.ready()
        _fast(group)
        yield group
    finally:
        group.close()


def _proxied(tmp_path: Path, name: str):
    """A pair where ``name`` reaches the hub through a proxy. Returns (group, proxy)."""
    hub_port = free_port()
    proxy = Proxy(hub_port)

    group = Group(tmp_path, names=("laptop", "phone"), via={name: proxy.port}, hub_port=hub_port)
    group.ready()
    _fast(group)
    return group, proxy


def _confirmed(group: Group, name: str) -> bool:
    return group.nodes[name].unconfirmed is None


def test_a_confirmed_clip_is_sent_once_and_the_feed_says_when_it_arrived(pair: Group) -> None:
    sub = pair.daemons["laptop"].open_subscription()
    sent = pair.nodes["laptop"].state_stats.sent
    pair.copy("laptop", "hello")
    assert pair.nodes["laptop"].unconfirmed is None
    pair.pump(lambda: pair.text("phone") == "hello" and _confirmed(pair, "laptop"))
    pair.settle(rounds=40)
    assert pair.nodes["laptop"].state_stats.sent == sent + 1
    flows = [e for e in _drain(sub) if e["event"] == "flow"]
    assert [f["dir"] for f in flows] == ["out", "arrived"]
    sub.close()


def test_a_lost_clip_is_sent_again(pair: Group) -> None:
    link = pair.nodes["phone"]._link  # noqa: SLF001
    deliver = link._on_payload  # noqa: SLF001
    lost: list[bytes] = []

    def lossy(sender, payload):
        if payload.startswith(STATE_MAGIC) and not lost:
            lost.append(payload)
            return
        deliver(sender, payload)

    link.set_on_payload(lossy)
    pair.copy("laptop", "lost the first time")
    pair.pump(lambda: pair.text("phone") == "lost the first time" and _confirmed(pair, "laptop"))
    assert lost and _writes(pair, "phone") == ["lost the first time"]


def test_a_lost_confirmation_does_not_apply_the_clip_twice(pair: Group) -> None:
    link = pair.nodes["phone"]._link  # noqa: SLF001
    send = link.send_control
    lost: list[str] = []

    def lossy(text):
        if '"type":"ack"' in text and not lost:
            lost.append(text)
            return
        send(text)

    link.send_control = lossy
    pair.copy("laptop", "confirmed twice")
    pair.pump(lambda: bool(lost))
    assert pair.nodes["laptop"].unconfirmed is not None
    pair.pump(lambda: _confirmed(pair, "laptop"))
    pair.settle()
    assert _writes(pair, "phone") == ["confirmed twice"]
    assert "confirmed twice" not in lost[0], "a confirmation is an ID, never content"


def test_a_sender_on_a_half_open_connection_reconnects_and_sends(tmp_path: Path) -> None:
    group, proxy = _proxied(tmp_path, "laptop")
    try:
        proxy.go_half_open()
        group.copy("laptop", "into the void")
        group.pump(lambda: group.text("phone") == "into the void", timeout=30)
        group.pump(lambda: _confirmed(group, "laptop"))
        assert _writes(group, "phone") == ["into the void"]
    finally:
        group.close()
        proxy.close()


def test_a_receiver_on_a_half_open_connection_gets_it_after_reconnecting(tmp_path: Path) -> None:
    group, proxy = _proxied(tmp_path, "phone")
    try:
        # A short keepalive for the next connection, then drop to get one.
        link = group.nodes["phone"]._link  # noqa: SLF001
        first = link._ws  # noqa: SLF001
        link._keepalive = 0.3  # noqa: SLF001
        link.drop()
        group.pump(lambda: link.connected and link._ws is not first)  # noqa: SLF001
        group.settle()
        proxy.go_half_open()
        group.copy("laptop", "phone cannot hear")
        group.pump(lambda: group.text("phone") == "phone cannot hear", timeout=30)
        assert _writes(group, "phone") == ["phone cannot hear"]
    finally:
        group.close()
        proxy.close()


def test_a_device_that_comes_back_gets_only_the_latest_clip(tmp_path: Path) -> None:
    group, proxy = _proxied(tmp_path, "phone")
    try:
        proxy.cut()
        group.pump(lambda: not group.nodes["phone"].connected)
        group.settle()
        for text in ("older", "latest"):
            group.copy("laptop", text)
            group.settle()
        proxy.refuse = False
        group.pump(lambda: group.text("phone") == "latest")
        group.settle()
        assert _writes(group, "phone") == ["latest"]
    finally:
        group.close()
        proxy.close()


def test_a_newer_clip_stops_the_retries_of_the_old_one(pair: Group) -> None:
    link = pair.nodes["phone"]._link  # noqa: SLF001
    send = link.send_control
    link.send_control = lambda text: None if '"type":"ack"' in text else send(text)
    pair.copy("laptop", "never confirmed")
    pair.pump(lambda: pair.text("phone") == "never confirmed")
    assert pair.nodes["laptop"].unconfirmed is not None

    link.send_control = send
    pair.copy("phone", "newer, from the phone")
    pair.pump(lambda: pair.text("laptop") == "newer, from the phone")
    assert pair.nodes["laptop"].unconfirmed is None
    sent = pair.nodes["laptop"].state_stats.sent
    pair.settle(rounds=60)
    assert pair.nodes["laptop"].state_stats.sent == sent
    assert pair.text("phone") == "newer, from the phone"


def test_pause_stops_the_retries(pair: Group) -> None:
    link = pair.nodes["phone"]._link  # noqa: SLF001
    send = link.send_control
    link.send_control = lambda text: None if '"type":"ack"' in text else send(text)
    pair.copy("laptop", "then paused")
    pair.pump(lambda: pair.text("phone") == "then paused")
    pair.daemons["laptop"].handle_control("pause on")
    assert pair.nodes["laptop"].unconfirmed is None


def test_an_older_peer_without_acks_still_gets_the_clip_and_nothing_is_retried(
    pair: Group,
) -> None:
    got: list[bytes] = []
    controls: list[dict] = []
    old = Link(
        f"ws://127.0.0.1:{pair.hub.port}/",
        TOKEN,
        hello=Hello(device_id="old", name="Old", group_id="g"),
        on_payload=lambda _s, payload: got.append(payload),
        on_ack=controls.append,
    )
    old.connect()
    try:
        old.send_control(encode_state_sync())
        pair.settle()
        pair.nodes["phone"].stop()
        pair.settle()
        sent = pair.nodes["laptop"].state_stats.sent
        before = len(got)
        pair.daemons.pop("phone")
        pair.copy("laptop", "for an old peer")
        pair.pump(lambda: len(got) > before)
        pair.pump(lambda: _confirmed(pair, "laptop"))
        pair.settle(rounds=60)
        assert len(got) == before + 1
        assert pair.nodes["laptop"].state_stats.sent == sent + 1
        assert controls == [], "a peer that did not ask hears nothing about acks"
    finally:
        old.close()


def test_an_older_hub_without_acks(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("meshcore.hub.CONTROL_ACK_SUB", "not-known-to-an-old-hub")
    group = Group(tmp_path, names=("laptop", "phone"))
    try:
        group.ready()
        _fast(group)
        sent = group.nodes["laptop"].state_stats.sent
        group.copy("laptop", "old hub")
        group.pump(lambda: group.text("phone") == "old hub")
        group.settle(rounds=60)
        assert group.nodes["laptop"].state_stats.sent == sent + 1, "no retries without ack_ready"
        assert _writes(group, "phone") == ["old hub"]
    finally:
        group.close()


@pytest.mark.parametrize("sender", ["n0", "n1"])
def test_when_one_of_the_two_devices_is_the_hub(tmp_path: Path, sender: str) -> None:
    cluster = build_cluster(
        [
            {"device_id": "n0", "perm": 0, "extra": {"state_dir": str(tmp_path / "n0")}},
            {"device_id": "n1", "perm": 1, "extra": {"state_dir": str(tmp_path / "n1")}},
        ]
    )
    clips, daemons = {}, {}
    try:
        for view in cluster.nodes:
            name = view.device_id
            clips[name] = FakeClipboard()
            daemons[name] = ClipboardDaemon(
                DaemonConfig(device_id=name, token=TOKEN, name=name),
                clipboard=clips[name],
                transport=MeshStateTransport(view.node),
                rules=Rules(tmp_path / name / "rules.json"),
            )
            daemons[name].connect()

        def pump(done) -> bool:
            def step() -> bool:
                for daemon in daemons.values():
                    daemon.poll_once()
                return done()

            return wait_until(step, timeout=15, interval=0.02)

        hub, member = cluster.nodes
        assert pump(lambda: hub.is_hub and member.node.connected and member.hub_id == "n0")
        other = "n1" if sender == "n0" else "n0"
        sending = next(v.node for v in cluster.nodes if v.device_id == sender)
        sub = daemons[sender].open_subscription()
        assert pump(lambda: len(daemons[sender].status_snapshot()["devices"]) >= 2)
        clips[sender].set_payload(text_payload("across the hub device"))
        assert pump(lambda: clips[other].payload is not None and clips[other].payload.text)
        assert pump(lambda: sending.unconfirmed is None)
        events: list[dict] = []

        def arrived() -> bool:
            events.extend(e for e in _drain(sub) if e["event"] == "flow")
            return any(e["dir"] == "arrived" and e["to"] == [other] for e in events)

        assert pump(arrived)
        sub.close()
    finally:
        for daemon in daemons.values():
            daemon.close()
        stop_all(cluster)
