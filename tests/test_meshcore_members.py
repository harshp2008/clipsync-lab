"""The signed device list (meshcore.members) and revoke with a new key, over real sockets."""

from __future__ import annotations

import base64
import json
import stat
import time

import pytest

from meshcore import membership, pairing
from meshcore.config import GroupConfig, MeshConfig, PeerConfig, RelayConfig
from meshcore.crypto import new_group_key
from meshcore.link import probe_hub
from meshcore.members import (
    Identity,
    LogError,
    MemberLog,
    MemberStore,
    load_group_secrets,
    save_group_secrets,
    token_hash,
)
from meshcore.node import Node
from meshcore.pairing import PairingError, make_info, parse_info
from tests.ports import free_port

KEY = "UvgSaNLtITW5BN3E5_vIkyLn5hPCuX6iZjxVJpDlKr8="
TOKEN = "members-test-token-0123456789"


def wait_for(check, timeout=15.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        value = check()
        if value:
            return value
        time.sleep(0.05)
    raise AssertionError("timed out")


class Dev:
    def __init__(self, tmp_path, name):
        self.id = name
        self.identity = Identity.load(tmp_path / name)
        self.record = parse_info(make_info(
            device_id=name, name=name.title(), kind="laptop", role="device",
            sign=self.identity.sign.public, box=self.identity.box.public,
        ))


@pytest.fixture
def trio(tmp_path):
    a, b, c = (Dev(tmp_path, n) for n in ("a", "b", "c"))
    log = MemberLog("fam")
    log.append(log.make_create(a.identity, a.record, TOKEN, KEY))
    log.append(log.make_add(a.identity, "a", b.record))
    log.append(log.make_add(b.identity, "b", c.record))
    return log, a, b, c


# -- the log ------------------------------------------------------------------------


def test_create_add_remove(trio):
    log, a, b, c = trio
    assert list(log.devices) == ["a", "b", "c"]
    assert log.token_hash == token_hash(TOKEN)
    assert log.created_with(KEY) and not log.created_with(new_group_key())
    fresh = new_group_key()
    log.append(log.make_remove(b.identity, "b", "c", "new-token", fresh))
    assert list(log.devices) == ["a", "b"]
    assert log.secrets_for("a", a.identity.box) == ("new-token", fresh)
    assert log.secrets_for("b", b.identity.box) == ("new-token", fresh)
    with pytest.raises(LogError):
        log.secrets_for("c", c.identity.box)
    with pytest.raises(LogError):  # another device's box does not open with my key
        log.secrets_for("a", c.identity.box)
    assert log.removal_of(c.identity.sign.public) == 4
    text = json.dumps(log.entries) + "".join(
        base64.b64decode(e["b"]).decode() for e in log.entries
    )
    for secret in (TOKEN, KEY, "new-token", fresh):
        assert secret not in text


def test_a_removed_device_cannot_write_and_may_come_back(trio):
    log, a, _b, c = trio
    forged = log.make_add(c.identity, "c", Dev.__new__(Dev) and a.record)
    log.append(log.make_remove(a.identity, "a", "c", "t2", KEY))
    with pytest.raises(LogError):
        log.append(forged)
    with pytest.raises(LogError, match="not in the group"):
        log.append(log.make_remove(c.identity, "c", "a", "t3", KEY))
    log.append(log.make_add(a.identity, "a", c.record))
    assert "c" in log.devices and log.removal_of(c.identity.sign.public) is None


def test_the_hub_cannot_forge_or_change_entries(trio, tmp_path):
    log, a, _b, _c = trio
    evil = Dev(tmp_path, "evil")
    with pytest.raises(LogError, match="bad signature"):
        log.append(log.make_add(evil.identity, "a", evil.record))
    good = log.make_add(a.identity, "a", evil.record)
    changed = json.loads(base64.b64decode(good["b"]))
    changed["device"]["name"] = "Other"
    with pytest.raises(LogError, match="bad signature"):
        log.append({**good, "b": base64.b64encode(json.dumps(changed).encode()).decode()})
    other = MemberLog("other-group")  # an entry counts only in its own group
    with pytest.raises(LogError):
        other.append(log.entries[0])


@pytest.mark.parametrize("bad", [
    None, {}, {"b": 1}, {"b": "!!"}, {"b": base64.b64encode(b"[]").decode()},
    {"b": base64.b64encode(b'{"v":2}').decode(), "s": ""}, {"b": "A" * 100000},
])
def test_nonsense_entries(trio, bad):
    log = trio[0]
    before = log.head
    with pytest.raises(LogError):
        log.append(bad)
    assert log.head == before


def test_a_removal_needs_a_new_token_and_not_oneself(trio):
    log, a, _b, _c = trio
    with pytest.raises(LogError):
        log.append(log.make_remove(a.identity, "a", "b", TOKEN, KEY))
    with pytest.raises(LogError):
        log.append(log.make_remove(a.identity, "a", "a", "t2", KEY))


def test_store_takes_longer_lists_only_and_keeps_them(trio, tmp_path):
    log, a, _b, _c = trio
    path = tmp_path / "s" / "members.fam.json"
    store = MemberStore("fam", path)
    seen = []
    store.on_change(lambda old, new: seen.append((len(old), len(new))))
    with pytest.raises(LogError):
        store.offer(log.entries)  # nothing vouches for a first list
    assert store.offer(log.entries[:2], first=lambda new: new.created_with(KEY))
    assert store.offer(log.entries)
    assert not store.offer(log.entries) and not store.offer(log.entries[:1])
    assert seen == [(0, 2), (2, 3)]
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert MemberStore("fam", path).log.head == log.head


def test_lists_that_grew_apart(trio, tmp_path):
    log, a, b, _c = trio
    d, e = Dev(tmp_path, "d"), Dev(tmp_path, "e")
    left, right = log.copy(), log.copy()
    left.append(left.make_add(a.identity, "a", d.record))
    right.append(right.make_add(b.identity, "b", e.record))
    store = MemberStore("fam")
    store.offer(left.entries, first=lambda _new: True)
    assert not store.offer(right.entries)  # a hub keeps its own
    assert store.offer(right.entries, from_hub=True)  # a member goes over; d asks again
    assert "e" in store.log.devices and "d" not in store.log.devices
    # Never back past a removal: that would bring the removed device back.
    gone = log.copy()
    gone.append(gone.make_remove(a.identity, "a", "b", "t2", KEY))
    store = MemberStore("fam")
    store.offer(gone.entries, first=lambda _new: True)
    with pytest.raises(LogError, match="grew apart"):
        store.offer(right.entries, from_hub=True)


def test_a_token_changed_by_hand_wins_over_the_list(trio, tmp_path):
    log = trio[0]
    state = tmp_path / "state"
    MemberStore.adopt(state, "fam", log.entries)
    save_group_secrets(state, "fam", "t2", KEY)
    assert len(MemberStore.for_config(state, "fam", TOKEN).log) == 3
    assert len(MemberStore.for_config(state, "fam", "typed-by-hand").log) == 0
    assert load_group_secrets(state, "fam") is None
    assert (state / "members.fam.json.old").exists()


# -- nodes --------------------------------------------------------------------------


class Net:
    """A relay and members, all on loopback; every node is stopped at the end."""

    def __init__(self, tmp_path):
        self.tmp = tmp_path
        self.port = free_port()
        self.nodes: list[Node] = []
        self.box = self.relay()

    def relay(self):
        node = Node(MeshConfig(
            device_id="box", name="Box", token="unused", role="relay",
            serve_groups=(GroupConfig("fam", TOKEN),), bind="127.0.0.1", port=self.port,
            state_dir=str(self.tmp / "box"),
        ))
        node.start()
        self.nodes.append(node)
        return node

    def member(self, device_id, *, new_build=True, relay=True, start=True, **kw):
        node = Node(MeshConfig(
            device_id=device_id, name=device_id.title(), token=TOKEN, group_id="fam", e2e_key=KEY,
            bind="127.0.0.1", port=kw.pop("port", None) or free_port(), heartbeat=0.3, debounce=0.0,
            state_dir=str(self.tmp / device_id), kind="laptop",
            relay=RelayConfig(f"ws://127.0.0.1:{self.port}/", "box") if relay else None, **kw,
        ))
        if new_build:
            node.enable_pairing()
        node.got = []
        node.on_state(lambda key, author, payload: node.got.append((author, payload)))
        if start:
            node.start()
        self.nodes.append(node)
        return node


@pytest.fixture
def net(tmp_path, monkeypatch):
    monkeypatch.setattr(membership, "CATCH_UP_EVERY_S", 0.5)
    monkeypatch.setattr(pairing, "PBKDF2_ROUNDS", 1000)
    net = Net(tmp_path)
    yield net
    for node in reversed(net.nodes):
        node.stop()


def ids(node):
    return set(node._log.devices)


def test_devices_with_a_manual_config_list_themselves(net):
    a, b = net.member("a"), net.member("b")
    old = net.member("old", new_build=False)
    wait_for(lambda: ids(a) == ids(b) == {"a", "b"})
    wait_for(lambda: old.hub_id == "box" and len(a.list_devices()) == 3)
    listed = {d["id"]: (d["listed"], d["online"], d["self"]) for d in a.list_devices()}
    assert listed == {"a": (True, True, True), "b": (True, True, False), "old": (False, True, False)}


def test_revoke_gives_the_others_a_new_key_and_shuts_the_device_out(net):
    a, b, c = (net.member(n) for n in "abc")
    wait_for(lambda: ids(a) == ids(b) == ids(c) == {"a", "b", "c"})
    a.publish_state("clip", b"before")
    wait_for(lambda: ("a", b"before") in b.got and ("a", b"before") in c.got)

    assert a.revoke("c") == []
    wait_for(lambda: c.removed and not c.connected)
    wait_for(lambda: a._config.token == b._config.token != TOKEN)
    wait_for(lambda: a.hub_id == b.hub_id == "box" and a.connected and b.connected)
    assert a._config.e2e_key == b._config.e2e_key != KEY
    b.publish_state("clip", b"after")
    wait_for(lambda: ("b", b"after") in a.got)
    assert all(payload != b"after" for _who, payload in c.got)
    # The old token opens nothing any more, the new one does; also after the box restarts.
    url = f"ws://127.0.0.1:{net.port}/"
    assert not probe_hub(url, TOKEN, 2.0)
    net.box.stop()
    net.relay()
    assert not probe_hub(url, TOKEN, 2.0)
    assert probe_hub(url, a._config.token, 2.0)
    # A removed device stays out after a restart.
    c.start()
    assert not c.connected and c.removed


def test_a_device_that_was_away_catches_up(net):
    a, b, c = (net.member(n) for n in "abc")
    wait_for(lambda: ids(a) == ids(b) == ids(c) == {"a", "b", "c"})
    b.stop()
    c.stop()
    a.revoke("c")
    wait_for(lambda: a.connected and a._config.token != TOKEN)
    # Both come back with the old token, as after a restart of the program.
    b2, c2 = net.member("b"), net.member("c")
    wait_for(lambda: b2._config.token == a._config.token and b2.hub_id == "box")
    wait_for(lambda: c2.removed)
    a.publish_state("clip", b"again")
    wait_for(lambda: ("a", b"again") in b2.got)
    b2.stop()
    b3 = net.member("b", start=False)  # the new key is on disk
    assert b3._config.token == a._config.token


def test_revoking_an_old_build_changes_the_key(net):
    a, b = net.member("a"), net.member("b")
    net.member("old", new_build=False)
    net.member("old2", new_build=False)
    wait_for(lambda: ids(a) == ids(b) == {"a", "b"} and len(a.list_devices()) == 4)
    assert a.revoke("old") == ["old2"]  # it has to join again
    wait_for(lambda: a._config.token == b._config.token != TOKEN and a.connected and b.connected)
    assert not probe_hub(f"ws://127.0.0.1:{net.port}/", TOKEN, 2.0)


def test_revoke_without_a_relay(net):
    port = free_port()
    a = net.member("a", relay=False, port=port, perm=1)
    peer = (PeerConfig(device_id="a", name="A", address=f"127.0.0.1:{port}"),)
    b = net.member("b", relay=False, peers=peer, will_hub=False)
    c = net.member("c", relay=False, peers=peer, will_hub=False)
    wait_for(lambda: b.hub_id == c.hub_id == "a" and a.is_hub)
    wait_for(lambda: ids(a) == ids(b) == ids(c) == {"a", "b", "c"})
    b.revoke("c")
    wait_for(lambda: c.removed)
    wait_for(lambda: a._config.token == b._config.token != TOKEN and b.hub_id == "a" and b.connected)
    b.publish_state("clip", b"x")
    wait_for(lambda: ("b", b"x") in a.got)


def test_what_revoke_refuses(net):
    a, b = net.member("a"), net.member("b")
    wait_for(lambda: ids(a) == {"a", "b"})
    for wrong, why in (("a", "this device"), ("box", "relay"), ("nobody", "no such")):
        with pytest.raises(PairingError, match=why):
            a.revoke(wrong)
    net.box.stop()
    wait_for(lambda: a.is_hub)
    with pytest.raises(PairingError, match="relay is not reachable"):
        a.revoke("b")
    assert ids(a) == {"a", "b"} and a._config.token == TOKEN and b._config.token == TOKEN


def test_two_removals_at_once(net):
    import threading

    a, b, c, d = (net.member(n) for n in "abcd")
    wait_for(lambda: ids(a) == ids(b) == {"a", "b", "c", "d"} == ids(c) == ids(d))
    errors = []

    def go(node, gone):
        try:
            node.revoke(gone)
        except PairingError as exc:
            errors.append(str(exc))

    threads = [threading.Thread(target=go, args=x) for x in ((a, "c"), (b, "d"))]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    # One of them may have to be repeated (its connection changed key meanwhile), but the
    # two devices left agree, and nobody is left with a half change.
    wait_for(lambda: a._log.head == b._log.head and a._config.token == b._config.token)
    wait_for(lambda: a.connected and b.connected and a.hub_id == b.hub_id == "box")
    assert ids(a) < {"a", "b", "c", "d"} and {"a", "b"} <= ids(a), errors
