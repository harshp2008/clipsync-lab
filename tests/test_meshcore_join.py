"""Joining over real sockets: the hub's /pair broker, Node.approve_join and enroll.join."""

from __future__ import annotations

import asyncio
import json
import threading
import time
from pathlib import Path

import pytest

from meshcore import enroll, pairing, rendezvous
from meshcore.config import MeshConfig, RelayConfig, GroupConfig
from meshcore.crypto import PrivateKey
from meshcore.link import ws_connect_open, ws_serve
from meshcore.node import Node
from meshcore.pairing import Joiner, PairingError, WrongCode, make_info
from tests.ports import free_port

KEY = "UvgSaNLtITW5BN3E5_vIkyLn5hPCuX6iZjxVJpDlKr8="
TOKEN = "join-test-token-0123456789"


@pytest.fixture(autouse=True)
def fast_pbkdf2(monkeypatch):
    monkeypatch.setattr(pairing, "PBKDF2_ROUNDS", 1000)


def wait_for(check, timeout=10.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        value = check()
        if value:
            return value
        time.sleep(0.05)
    raise AssertionError("timed out")


def member(tmp_path: Path, device_id="laptop", **kw) -> Node:
    cfg = MeshConfig(
        device_id=device_id, name=device_id.title(), token=TOKEN, group_id="fam",
        e2e_key=KEY, bind="127.0.0.1", port=kw.pop("port", free_port()),
        state_dir=str(tmp_path / device_id), debounce=0.0, **kw,
    )
    node = Node(cfg)
    node.enable_pairing()
    node.start()
    return node


def new_joiner(device_id="old-laptop", role="device") -> Joiner:
    ident = PrivateKey()
    info = make_info(device_id=device_id, name="Old laptop", kind="laptop", role=role,
                     sign=ident.public, box=PrivateKey().public)
    return Joiner(info, ident)


class Background:
    """enroll.join in a thread."""

    def __init__(self, candidates, joiner):
        self.result = None
        self.error = None
        self.said: list[str] = []
        self.thread = threading.Thread(target=self._run, args=(candidates, joiner), daemon=True)
        self.thread.start()

    def _run(self, candidates, joiner):
        try:
            self.result = enroll.join(candidates, joiner, say=self.said.append)
        except Exception as exc:  # noqa: BLE001
            self.error = exc

    def wait(self, timeout=15.0):
        self.thread.join(timeout)
        assert not self.thread.is_alive()


def test_join_on_the_approvers_own_server(tmp_path):
    node = member(tmp_path)
    try:
        wait_for(lambda: node.is_hub)
        joiner = new_joiner()
        bg = Background([f"127.0.0.1:{node._config.port}"], joiner)
        requests = wait_for(node.pair_requests)
        assert requests[0]["via"] == "self"
        assert json.loads(requests[0]["info"])["id"] == "old-laptop"
        record = node.approve_join(requests[0]["room"], pairing.format_code(joiner.code))
        bg.wait()
        assert bg.error is None, bg.error
        assert record["id"] == "old-laptop"
        assert bg.result["token"] == TOKEN and bg.result["e2e_key"] == KEY
        assert bg.result["group"] == "fam" and bg.result["device_id"] == "old-laptop"
        wait_for(lambda: not node.pair_requests())
    finally:
        node.stop()


def test_join_through_a_relay_and_a_relay_gets_no_key(tmp_path):
    relay_port = free_port()
    relay = Node(MeshConfig(
        device_id="box", name="Box", token="unused", role="relay",
        serve_groups=(GroupConfig("fam", TOKEN),), bind="127.0.0.1", port=relay_port,
        state_dir=str(tmp_path / "box"),
    ))
    relay.start()
    node = member(tmp_path, relay=RelayConfig(f"ws://127.0.0.1:{relay_port}/", "box"))
    try:
        wait_for(lambda: node.hub_id == "box")
        joiner = new_joiner("box2", role="relay")
        bg = Background([f"127.0.0.1:{relay_port}"], joiner)
        requests = wait_for(node.pair_requests)
        assert requests[0]["via"] == "hub"
        node.approve_join(requests[0]["room"], joiner.code)
        bg.wait()
        assert bg.error is None, bg.error
        assert "e2e_key" not in bg.result
        assert bg.result["relay"] == {"address": f"ws://127.0.0.1:{relay_port}/", "device_id": "box"}
    finally:
        node.stop()
        relay.stop()


def test_wrong_code_then_right_code(tmp_path):
    node = member(tmp_path)
    try:
        wait_for(lambda: node.is_hub)
        joiner = new_joiner()
        bg = Background([f"127.0.0.1:{node._config.port}"], joiner)
        room = wait_for(node.pair_requests)[0]["room"]
        wrong = "ABCDEFGH" if joiner.code != "ABCDEFGH" else "HGFEDCBA"
        with pytest.raises(WrongCode) as exc:
            node.approve_join(room, wrong)
        assert exc.value.left == pairing.MAX_WRONG_CODES - 1
        node.approve_join(room, joiner.code)
        bg.wait()
        assert bg.error is None and bg.result["token"] == TOKEN
        assert any("wrong code" in line for line in bg.said)
    finally:
        node.stop()


def test_two_joins_at_once_get_distinct_ids(tmp_path):
    node = member(tmp_path)
    try:
        wait_for(lambda: node.is_hub)
        one, two = new_joiner("twin"), new_joiner("twin")
        bgs = [Background([f"127.0.0.1:{node._config.port}"], j) for j in (one, two)]
        requests = wait_for(lambda: len(node.pair_requests()) == 2 and node.pair_requests())
        by_pk = {r["pk"]: r["room"] for r in requests}
        first = node.approve_join(by_pk[one.public], one.code)
        second = node.approve_join(by_pk[two.public], two.code)
        for bg in bgs:
            bg.wait()
            assert bg.error is None
        assert (first["id"], second["id"]) == ("twin", "twin-2")
        assert [bg.result["device_id"] for bg in bgs] == ["twin", "twin-2"]
    finally:
        node.stop()


def test_a_taken_id_gets_a_suffix(tmp_path):
    node = member(tmp_path)
    try:
        wait_for(lambda: node.is_hub)
        joiner = new_joiner("laptop")  # the approver's own id
        bg = Background([f"127.0.0.1:{node._config.port}"], joiner)
        room = wait_for(node.pair_requests)[0]["room"]
        assert node.approve_join(room, joiner.code)["id"] == "laptop-2"
        bg.wait()
        assert bg.result["device_id"] == "laptop-2"
    finally:
        node.stop()


def test_approval_timeout_when_the_joiner_is_gone(tmp_path):
    node = member(tmp_path)
    try:
        wait_for(lambda: node.is_hub)
        joiner = new_joiner()
        request = joiner.open_message()

        async def open_and_leave():
            ws = await ws_connect_open(f"ws://127.0.0.1:{node._config.port}/pair")
            await ws.send(json.dumps(request))
            await asyncio.sleep(0.5)
            await ws.close()

        asyncio.run(open_and_leave())
        # Gone again: approving it is refused at once.
        wait_for(lambda: not node.pair_requests())
        with pytest.raises(PairingError, match="not waiting"):
            node.approve_join(request["room"], joiner.code)
    finally:
        node.stop()


def test_a_silent_joiner_times_out(tmp_path):
    node = member(tmp_path)
    try:
        wait_for(lambda: node.is_hub)
        joiner = new_joiner()
        hold = threading.Event()

        async def open_and_wait():
            ws = await ws_connect_open(f"ws://127.0.0.1:{node._config.port}/pair")
            await ws.send(json.dumps(joiner.open_message()))
            while not hold.is_set():
                await asyncio.sleep(0.05)
            await ws.close()

        t = threading.Thread(target=lambda: asyncio.run(open_and_wait()), daemon=True)
        t.start()
        room = wait_for(node.pair_requests)[0]["room"]
        start = time.monotonic()
        with pytest.raises(PairingError, match="did not answer"):
            node.approve_join(room, joiner.code, timeout=1.0)
        assert time.monotonic() - start < 5
        hold.set()
        t.join(5)
    finally:
        node.stop()


def test_old_hub_is_reported():
    port = free_port()
    started = threading.Event()
    stop = threading.Event()

    async def old_hub():
        async def handler(ws, *args):
            await ws.close()

        server = await ws_serve(handler, authorize=lambda auth: False, host="127.0.0.1", port=port)
        started.set()
        while not stop.is_set():
            await asyncio.sleep(0.05)
        server.close()
        await server.wait_closed()

    t = threading.Thread(target=lambda: asyncio.run(old_hub()), daemon=True)
    t.start()
    started.wait(5)
    try:
        with pytest.raises(enroll.JoinError, match="older build"):
            enroll.join([f"127.0.0.1:{port}"], new_joiner())
    finally:
        stop.set()
        t.join(5)


def test_nobody_listening():
    with pytest.raises(enroll.JoinError, match="no clipsync hub answered"):
        enroll.join([f"127.0.0.1:{free_port()}"], new_joiner())


def test_broker_limits():
    sent: list[str] = []
    broker = rendezvous.PairBroker()
    reqs = [new_joiner().open_message() for _ in range(rendezvous.MAX_ROOMS + 1)]
    for i in range(rendezvous.MAX_ROOMS_PER_ADDRESS):
        assert broker.open(("a", i), "10.0.0.1", json.dumps(reqs[i]), sent.append) is None
    assert broker.open(("a", 9), "10.0.0.1", json.dumps(reqs[3]), sent.append) == "busy"
    for i in range(rendezvous.MAX_ROOMS_PER_ADDRESS, rendezvous.MAX_ROOMS):
        assert broker.open(("b", i), f"10.0.1.{i}", json.dumps(reqs[i]), sent.append) is None
    assert broker.open("c", "10.0.2.1", json.dumps(reqs[-1]), sent.append) == "busy"
    assert broker.open("d", "10.0.2.2", "not json", sent.append) == "invalid request"
    assert broker.open("e", "10.0.2.3", json.dumps(reqs[0]), sent.append) is not None
    assert not broker.from_joiner(("a", 0), "x" * (rendezvous.MAX_JOINER_MESSAGE_CHARS + 1))
    # A member that never subscribed cannot talk to a room.
    assert not broker.from_member("stranger", reqs[0]["room"], {"step": "accept"})


def test_broker_rooms_expire():
    now = [0.0]
    broker = rendezvous.PairBroker(clock=lambda: now[0])
    req = new_joiner().open_message()
    assert broker.open("j", "h", json.dumps(req), lambda _t: None) is None
    now[0] = rendezvous.ROOM_LIFETIME_S + 1
    assert broker.waiting() == []
