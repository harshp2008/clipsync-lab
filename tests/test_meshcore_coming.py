"""Early signal for a value on its way (meshcore.coming), docs/design/incoming-status-feed.md
section 3 and its test plan 12.1 (M1 to M9), over a real hub on 127.0.0.1.

Raw links stand in for members so that every frame a receiver gets can be checked in order;
the node tests at the end check the same through ``Node`` (client and hub roles).
"""

from __future__ import annotations

import ast
import threading
import time
from pathlib import Path

import pytest

import meshcore.hub as hub_module
from meshcore.coming import (
    MAX_PENDING_PER_AUTHOR,
    Announced,
    decode_coming,
    encode_coming_sub,
    encode_state_coming,
    encode_state_dropped,
    parse_version,
    version_list,
)
from meshcore.config import GroupConfig, MeshConfig, RelayConfig
from meshcore.coordination import StateVersion
from meshcore.hub import HubServer
from meshcore.link import Link
from meshcore.messages import (
    CONTROL_STATE_COMING,
    STATE_MAGIC,
    Hello,
    decode_control,
    decode_state_frame_ex,
    encode_state_frame,
    encode_state_sync,
)
from meshcore.node import Node
from tests.ports import free_port

TOKEN = "c" * 32
KEY = "clipboard"
REPO = Path(__file__).resolve().parents[1]


def _now_ms() -> int:
    return int(time.time() * 1000)


def wait_until(done, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while not done():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.01)


class Member:
    """A raw link with a hello; records every frame it gets, in order."""

    def __init__(self, port: int, device_id: str, *, coming: bool = True, sync: bool = True) -> None:
        self.id = device_id
        self.log: list[tuple] = []
        self._lock = threading.Lock()
        self.link = Link(
            f"ws://127.0.0.1:{port}/",
            TOKEN,
            hello=Hello(device_id=device_id, name=device_id.title(), group_id="g"),
            reconnect=False,
            on_coming=self._coming,
            on_payload=self._payload,
        )
        self.link.connect()
        if coming:
            self.link.send_control(encode_coming_sub())
        if sync:
            self.link.send_control(encode_state_sync())

    def _coming(self, event: dict) -> None:
        with self._lock:
            self.log.append(("coming", event))

    def _payload(self, _sender, payload: bytes) -> None:
        if payload.startswith(STATE_MAGIC):
            with self._lock:
                self.log.append(("frame", decode_state_frame_ex(payload).version))

    def entries(self, kind: str | None = None) -> list[tuple]:
        with self._lock:
            return [e for e in self.log if kind is None or e[0] == kind]

    def events(self, name: str) -> list[dict]:
        return [e[1] for e in self.entries("coming") if e[1]["event"] == name]

    def shape(self) -> list[tuple]:
        """The log as (what, phase or reason or version) tuples, ``ready`` left out."""
        out = []
        for kind, item in self.entries():
            if kind == "frame":
                out.append(("frame", item))
            elif item["event"] == "coming":
                out.append(("coming", item["phase"], item["version"]))
            elif item["event"] == "dropped":
                out.append(("dropped", item["reason"], item["version"]))
        return out

    def announce(self, version: StateVersion, size: int, *, to=None, mime="image/png") -> None:
        self.link.send_control(encode_state_coming(KEY, version, size, mime=mime, to=to))

    def send(self, version: StateVersion, body: bytes = b"x" * 1000, *, to=None) -> bytes:
        frame = encode_state_frame(KEY, version, body, to=to, mime="image/png")
        self.link.send(frame)
        return frame

    def close(self) -> None:
        self.link.close()


@pytest.fixture()
def hub():
    server = HubServer(groups=(GroupConfig("g", TOKEN),), host="127.0.0.1", port=0)
    server.start()
    members: list[Member] = []

    def join(device_id: str, **kwargs) -> Member:
        member = Member(server.port, device_id, **kwargs)
        members.append(member)
        if kwargs.get("coming", True):
            wait_until(lambda: member.events("ready"))
        return member

    server.join = join  # type: ignore[attr-defined]
    try:
        yield server
    finally:
        for member in members:
            member.close()
        server.stop()


def _settle() -> None:
    time.sleep(0.3)


# -- messages ------------------------------------------------------------------------


def test_messages_round_trip_and_bad_ones_are_dropped() -> None:
    v = StateVersion(1766640000100, 0, "tablet-1")
    assert parse_version(version_list(v)) == v
    text = encode_state_coming(KEY, v, 8392012, mime="image/png", to=["laptop-1"])
    kind, data = decode_control(text)
    event = decode_coming(kind, data)
    assert event == {
        "event": "coming", "key": KEY, "version": v, "wire_bytes": 8392012,
        "mime": "image/png", "to": ("laptop-1",), "phase": "sending",
    }
    kind, data = decode_control(encode_state_dropped(KEY, v, "superseded"))
    assert decode_coming(kind, data) == {
        "event": "dropped", "key": KEY, "version": v, "reason": "superseded"
    }
    good = dict(decode_control(text)[1])
    for field, bad in (
        ("v", 2), ("v", True), ("key", "Bad Key"), ("ver", [1, 2]), ("ver", [1, 0, ""]),
        ("wire_bytes", -1), ("wire_bytes", "9"), ("mime", "not a mime"), ("phase", "later"),
        ("to", "laptop-1"), ("to", [""]),
    ):
        assert decode_coming(CONTROL_STATE_COMING, {**good, field: bad}) is None, (field, bad)
    # No content anywhere: the frame holds only what the clear header already has.
    assert set(good) == {"type", "v", "key", "ver", "wire_bytes", "mime", "to", "phase"}


def test_the_wire_names_have_no_clipboard_words() -> None:
    source = (REPO / "meshcore" / "coming.py").read_text()
    names = [n.value for n in ast.walk(ast.parse(source)) if isinstance(n, ast.Constant)
             and isinstance(n.value, str) and n.value.startswith(("coming", "state_"))]
    assert names and not [n for n in names if "clip" in n]


# -- M1 to M9 (design 12.1) ------------------------------------------------------------


def test_m1_coming_sub_is_answered_and_others_get_nothing_new(hub) -> None:
    receiver = hub.join("laptop")
    assert receiver.events("ready") == [{"event": "ready", "v": 1}]
    old = hub.join("old", coming=False)
    author = hub.join("tablet")
    v = StateVersion(_now_ms(), 0, "tablet")
    author.announce(v, 1100)
    author.send(v)
    wait_until(lambda: receiver.entries("frame") and old.entries("frame"))
    _settle()
    assert old.entries("coming") == [], "a member that did not subscribe gets no new frame"
    assert old.entries("frame") == [("frame", v)]


def test_m1_a_higher_version_is_answered_with_the_hubs_own(hub) -> None:
    member = hub.join("laptop", coming=False)
    member.link.send_control('{"type":"coming_sub","v":7}')
    wait_until(lambda: member.events("ready"))
    assert member.events("ready") == [{"event": "ready", "v": 1}]


def test_m1_coming_sub_before_hello_is_ignored(hub) -> None:
    link = Link(f"ws://127.0.0.1:{hub.port}/", TOKEN, hello=None, reconnect=False,
                on_coming=lambda e: pytest.fail(f"unexpected {e}"))
    link.connect()
    try:
        link.send_control(encode_coming_sub())
        _settle()
        assert link.connected
    finally:
        link.close()


def test_m3_announce_then_frame_arrives_in_order(hub) -> None:
    receiver = hub.join("laptop")
    author = hub.join("tablet")
    v = StateVersion(_now_ms(), 0, "tablet")
    author.announce(v, 1100)
    author.send(v)
    wait_until(lambda: receiver.entries("frame"))
    assert receiver.shape() == [
        ("coming", "sending", v), ("coming", "forwarding", v), ("frame", v)
    ]
    forwarding = receiver.events("coming")[1]
    frame_len = len(encode_state_frame(KEY, v, b"x" * 1000, mime="image/png"))
    assert forwarding["wire_bytes"] == frame_len and forwarding["mime"] == "image/png"
    assert author.entries("coming") == author.entries("coming")[:1], "the author hears only ready"
    assert hub.announced_count("g") == 0, "forgotten once the frame came"


def test_m3_a_sender_that_does_not_announce_still_gives_forwarding(hub) -> None:
    receiver = hub.join("laptop")
    author = hub.join("phone", coming=False)
    v = StateVersion(_now_ms(), 0, "phone")
    author.send(v)
    wait_until(lambda: receiver.entries("frame"))
    assert receiver.shape() == [("coming", "forwarding", v), ("frame", v)]


def test_m4_an_announce_for_another_author_is_dropped(hub) -> None:
    receiver = hub.join("laptop")
    author = hub.join("tablet")
    author.announce(StateVersion(_now_ms(), 0, "someone-else"), 10)
    author.announce(StateVersion(_now_ms() + 3_600_000, 0, "tablet"), 10)  # skew over 300 s
    author.announce(StateVersion(_now_ms(), 1, "tablet"), hub._max_frame_bytes + 1)  # noqa: SLF001
    author.link.send_control('{"type":"state_coming","v":1,"key":"clipboard"}')  # malformed
    _settle()
    assert receiver.entries("coming") == receiver.entries("coming")[:1]  # only ready
    assert hub.announced_count("g") == 0


def test_m5_an_addressed_announce_goes_only_to_the_listed_devices(hub) -> None:
    listed = hub.join("laptop")
    other = hub.join("third")
    author = hub.join("tablet")
    v = StateVersion(_now_ms(), 0, "tablet")
    author.announce(v, 1100, to=["laptop"])
    author.send(v, to=["laptop"])
    wait_until(lambda: listed.entries("frame"))
    _settle()
    assert listed.shape() == [("coming", "sending", v), ("coming", "forwarding", v), ("frame", v)]
    assert listed.events("coming")[0]["to"] == ("laptop",)
    assert other.shape() == []


def test_m6_a_frame_older_than_the_hubs_value_gives_state_dropped(hub) -> None:
    receiver = hub.join("laptop")
    slow = hub.join("tablet")
    fast = hub.join("phone")
    now = _now_ms()
    older = StateVersion(now, 0, "tablet")
    newer = StateVersion(now + 5, 0, "phone")
    slow.announce(older, 1100)
    wait_until(lambda: receiver.events("coming"))
    fast.send(newer)
    wait_until(lambda: receiver.entries("frame"))
    slow.send(older)
    wait_until(lambda: receiver.events("dropped"))
    assert receiver.shape() == [
        ("coming", "sending", older),
        ("coming", "forwarding", newer),
        ("frame", newer),
        ("dropped", "superseded", older),
    ]
    assert hub.announced_count("g") == 0


def test_m6_an_announce_older_than_the_hubs_value_is_not_passed_on(hub) -> None:
    receiver = hub.join("laptop")
    author = hub.join("tablet")
    phone = hub.join("phone")
    now = _now_ms()
    phone.send(StateVersion(now + 5, 0, "phone"))
    wait_until(lambda: receiver.entries("frame"))
    author.announce(StateVersion(now, 0, "tablet"), 1100)
    _settle()
    assert [e for e in receiver.shape() if e[0] == "coming" and e[1] == "sending"] == []


def test_m6_a_rejected_frame_gives_state_dropped_rejected(hub, monkeypatch) -> None:
    receiver = hub.join("laptop")
    author = hub.join("tablet")
    v = StateVersion(_now_ms(), 0, "tablet")
    author.announce(v, 1100)
    wait_until(lambda: receiver.events("coming"))
    # The hub's clock jumps back: the frame is now too far ahead and refused.
    monkeypatch.setattr(hub, "_wall_clock", lambda: time.time() - 3600)
    author.send(v)
    wait_until(lambda: receiver.events("dropped"))
    assert receiver.shape() == [("coming", "sending", v), ("dropped", "rejected", v)]


def test_m7_the_replay_after_a_reconnect_is_announced_first(hub) -> None:
    author = hub.join("tablet")
    v = StateVersion(_now_ms(), 0, "tablet")
    author.send(v)
    wait_until(lambda: hub._state_registers["g"].get(KEY) is not None)  # noqa: SLF001
    late = hub.join("laptop")
    wait_until(lambda: late.entries("frame"))
    assert late.shape() == [("coming", "forwarding", v), ("frame", v)]


def test_m8_announces_without_frames_are_bounded(hub) -> None:
    receiver = hub.join("laptop")
    author = hub.join("tablet")
    base = _now_ms()
    for i in range(MAX_PENDING_PER_AUTHOR + 1):
        author.announce(StateVersion(base, i, "tablet"), 100)
    wait_until(lambda: len(receiver.events("coming")) == MAX_PENDING_PER_AUTHOR + 1)
    assert hub.announced_count("g", "tablet") == MAX_PENDING_PER_AUTHOR


def test_m8_the_memory_drops_the_oldest() -> None:
    memory = Announced(limit=2)
    a, b, c = (StateVersion(1, i, "x") for i in range(3))
    for v in (a, b, c):
        memory.add(KEY, v, {"laptop"})
    assert memory.pop(KEY, a) is None and memory.pop(KEY, c) == {"laptop"}
    assert memory.count() == 1


def test_m2_a_node_with_an_old_hub_never_announces(tmp_path: Path, monkeypatch) -> None:
    # An old hub: it does not know coming_sub, so it never answers coming_ready.
    monkeypatch.setattr(hub_module, "CONTROL_COMING_SUB", "not-known-here")
    server = HubServer(groups=(GroupConfig("g", TOKEN),), host="127.0.0.1", port=0)
    server.start()
    receiver = Member(server.port, "laptop")
    node = _node(tmp_path, "tablet", server.port)
    sent: list[str] = []
    try:
        node.start()
        wait_until(lambda: node.connected)
        link = node._link  # noqa: SLF001
        real = link.send_control
        link.send_control = lambda text: (sent.append(text), real(text))[1]
        _settle()
        node.publish_state(KEY, b"hello", mime="text/plain")
        wait_until(lambda: receiver.entries("frame"))
        assert not any('"state_coming"' in t for t in sent)
        assert receiver.entries("coming") == [], "and the old hub sends nothing new"
    finally:
        node.stop()
        receiver.close()
        server.stop()


# -- through Node -------------------------------------------------------------------------


def _node(tmp_path: Path, device_id: str, hub_port: int, **extra) -> Node:
    return Node(
        MeshConfig(
            device_id=device_id,
            name=device_id.title(),
            group_id="g",
            token=TOKEN,
            relay=RelayConfig(address=f"127.0.0.1:{hub_port}"),
            bind="127.0.0.1",
            port=free_port(),
            heartbeat=0.2,
            debounce=0.2,
            state_dir=str(tmp_path / device_id),
            **extra,
        )
    )


class Heard:
    def __init__(self, node: Node) -> None:
        self.log: list[tuple] = []
        node.on_state_coming(lambda k, v, n, m, p: self.log.append(("coming", p, v, n, m)))
        node.on_state_dropped(lambda k, v, r: self.log.append(("dropped", r, v)))
        node.on_clip(lambda k, v, payload: self.log.append(("clip", v)))


def test_a_node_announces_its_upload_once_the_hub_is_ready(tmp_path: Path) -> None:
    server = HubServer(groups=(GroupConfig("g", TOKEN),), host="127.0.0.1", port=0)
    server.start()
    sender = _node(tmp_path, "tablet", server.port)
    receiver = _node(tmp_path, "laptop", server.port)
    heard = Heard(receiver)
    sender.enable_coming()
    try:
        sender.start()
        receiver.start()
        wait_until(lambda: sender._hub_coming and receiver._hub_coming)  # noqa: SLF001
        sender.publish_state(KEY, b"p" * 50_000, mime="image/png")
        wait_until(lambda: any(e[0] == "clip" for e in heard.log))
        version = sender.get_state_version(KEY)
        phases = [e[1] for e in heard.log if e[0] == "coming"]
        assert phases == ["sending", "forwarding"]
        assert heard.log[-1] == ("clip", version)
        assert heard.log[0][3] > 50_000 and heard.log[0][4] == "image/png"
    finally:
        sender.stop()
        receiver.stop()
        server.stop()


def test_the_hubs_own_device_hears_announces_and_its_own_sends_are_forwarded_announced(
    tmp_path: Path,
) -> None:
    """Two members, no relay: n0 is the hub, so its own device is a receiver too."""
    from tests.acceptance.test_meshcore_hub import build_cluster, stop_all

    cluster = build_cluster(
        [
            {"device_id": "n0", "perm": 0, "extra": {"state_dir": str(tmp_path / "n0")}},
            {"device_id": "n1", "perm": 1, "extra": {"state_dir": str(tmp_path / "n1")}},
        ]
    )
    hub_node, member = cluster.nodes[0].node, cluster.nodes[1].node
    on_hub, on_member = Heard(hub_node), Heard(member)
    try:
        hub_node.start()
        member.start()
        wait_until(lambda: hub_node.is_hub and member.connected and member.hub_id == "n0", 15)
        wait_until(lambda: member._hub_coming)  # noqa: SLF001 - its link re-subscribed
        member.publish_state(KEY, b"from the member", mime="text/plain")
        wait_until(lambda: any(e[0] == "clip" for e in on_hub.log))
        assert [e[0] for e in on_hub.log] == ["coming", "clip"]
        assert on_hub.log[0][1] == "sending", "the hub's own device hears the upload start"
        hub_node.publish_state(KEY, b"from the hub", mime="text/plain")
        wait_until(lambda: any(e[0] == "clip" for e in on_member.log))
        assert [e[1] for e in on_member.log if e[0] == "coming"][-1] == "forwarding"
    finally:
        stop_all(cluster)


def test_a_node_reports_an_undecryptable_frame_as_dropped(tmp_path: Path) -> None:
    server = HubServer(groups=(GroupConfig("g", TOKEN),), host="127.0.0.1", port=0)
    server.start()
    receiver = _node(tmp_path, "laptop", server.port, e2e_key="A" * 43 + "=")
    heard = Heard(receiver)
    author = Member(server.port, "tablet")
    try:
        receiver.start()
        wait_until(lambda: receiver._hub_coming)  # noqa: SLF001
        v = StateVersion(_now_ms(), 0, "tablet")
        author.send(v, b"not encrypted with the group key")
        wait_until(lambda: any(e[0] == "dropped" for e in heard.log))
        assert heard.log[-1] == ("dropped", "undecryptable", v)
    finally:
        author.close()
        receiver.stop()
        server.stop()


def test_a_node_reports_a_frame_older_than_its_value_as_superseded(tmp_path: Path) -> None:
    node = _node(tmp_path, "laptop", free_port())
    heard = Heard(node)
    now = _now_ms()
    node._handle_client_payload(  # noqa: SLF001 - in-process, no hub needed
        None, encode_state_frame(KEY, StateVersion(now + 10, 0, "phone"), b"newer")
    )
    older = StateVersion(now, 0, "tablet")
    node._handle_client_payload(None, encode_state_frame(KEY, older, b"older"))  # noqa: SLF001
    node._handle_client_payload(  # noqa: SLF001 - the same newer one again: a duplicate, no drop
        None, encode_state_frame(KEY, StateVersion(now + 10, 0, "phone"), b"newer")
    )
    assert [e for e in heard.log if e[0] == "dropped"] == [("dropped", "superseded", older)]
