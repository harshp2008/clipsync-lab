"""Hub failure must "just work" (docs/project/14-backlog.md section 2).

Three whole clipsync daemons (fake clipboards) on real meshcore nodes, with a preferred
hub they can lose and get back. A "dead" or cut-off hub is silent, not closed: its
sockets drop every packet (tests/netdrop.py), so nothing is told and a clip that is on
its way never arrives.

The claims: nothing is lost, nothing is written twice, there is one hub again
afterwards, and the newest copy wins.
"""

from __future__ import annotations

from contextlib import contextmanager
import os
from pathlib import Path
import socket
import threading
import time
from typing import Iterator

import pytest
from cryptography.fernet import Fernet

from clipsync.clipboard import FakeClipboard
from clipsync.config import DaemonConfig
from clipsync.daemon import ClipboardDaemon
from clipsync.protocol import image_payload, text_payload
from clipsync.state_transport import MeshStateTransport
from meshcore.config import PeerConfig, RelayConfig
from meshcore.hub import HubServer
from meshcore.node import Node
from tests.netdrop import hub_sockets, network_drop
from tests.ports import free_port

TOKEN = "hub-failure-token"
KEY = Fernet.generate_key().decode("ascii")
NAMES = ("laptop", "phone", "tablet")
# Big enough that it is many packets, so "on its way" means something.
PICTURE = image_payload(b"\x89PNG\r\n\x1a\n" + os.urandom(2_000_000), "image/png")


def pump(daemons, predicate, timeout: float = 15.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        for daemon in daemons:
            daemon.poll_once()
        if predicate():
            return True
        time.sleep(0.01)
    return bool(predicate())


def settle(daemons, seconds: float = 2.0) -> None:
    """Keep running: a second delivery or an old clip coming back would show up now."""
    pump(daemons, lambda: False, seconds)


class Wire:
    """A forwarder in front of the hub that can stop part-way through a message.

    The devices talk to ``port``; it passes the bytes on. Armed, it goes silent once
    that many more bytes have gone one way, the way the hub's machine does when its
    power goes: no close, no reset, nothing more arrives.
    """

    def __init__(self, port: int, hub_port: int) -> None:
        self.hub_port = hub_port
        self.listener = socket.create_server(("127.0.0.1", port))
        self.listener.settimeout(0.05)
        self.ends: list[socket.socket] = []  # our end of each device's connection
        self.passed = {"up": 0, "down": 0}
        self.cut = threading.Event()  # set once the armed limit is reached
        self.stopped = threading.Event()
        self._limit: tuple[str, int] | None = None
        self._drop = None
        self._lock = threading.Lock()
        threading.Thread(target=self._accept, daemon=True).start()

    def arm(self, way: str, after: int) -> None:
        self._limit = (way, self.passed[way] + after)

    def _accept(self) -> None:
        while not self.stopped.is_set():
            try:
                device, _ = self.listener.accept()
            except TimeoutError:
                continue
            except OSError:
                return
            try:
                hub = socket.create_connection(("127.0.0.1", self.hub_port), timeout=2)
            except OSError:
                device.close()
                continue
            for end in (device, hub):
                end.settimeout(0.05)
            self.ends.append(device)
            for source, sink, way in ((device, hub, "up"), (hub, device, "down")):
                threading.Thread(target=self._pump, args=(source, sink, way), daemon=True).start()

    def _pump(self, source: socket.socket, sink: socket.socket, way: str) -> None:
        while not self.stopped.is_set() and not self.cut.is_set():
            try:
                chunk = source.recv(16 * 1024)
                if not chunk:
                    break
                with self._lock:
                    if self.cut.is_set():
                        return
                    self.passed[way] += len(chunk)
                    if self._limit and self._limit[0] == way and self.passed[way] >= self._limit[1]:
                        self._go_silent()
                        return
                sink.settimeout(5)
                sink.sendall(chunk)
                sink.settimeout(0.05)
            except TimeoutError:
                continue
            except OSError:
                break
        if not self.cut.is_set():
            for end in (source, sink):
                end.close()

    def _go_silent(self) -> None:
        self._drop = network_drop([self.listener, *[s for s in self.ends if s.fileno() != -1]])
        self._drop.__enter__()
        self.cut.set()

    def close(self) -> None:
        self.stopped.set()
        if self._drop is not None:
            self._drop.__exit__(None, None, None)
        for end in (self.listener, *self.ends):
            end.close()


class World:
    """The preferred hub ("relay") and which devices can reach which."""

    def __init__(self, through_wire: bool = False) -> None:
        self.port = free_port()
        self.hub_port = free_port() if through_wire else self.port
        self.wire = Wire(self.port, self.hub_port) if through_wire else None
        self.box: HubServer | None = None
        self.cut: set[frozenset[str]] = set()
        self._stoppers: list[threading.Thread] = []

    def can_reach(self, own: str, other: str) -> bool:
        return frozenset((own, other)) not in self.cut

    def start_box(self) -> None:
        deadline = time.monotonic() + 10.0
        while True:
            try:
                box = HubServer(token=TOKEN, port=self.hub_port)
                box.start()
                break
            except OSError:
                if time.monotonic() > deadline:
                    raise
                time.sleep(0.1)
        self.box = box
        self.cut = {pair for pair in self.cut if "relay" not in pair}

    def lose_box(self) -> None:
        self.cut |= {frozenset((name, "relay")) for name in NAMES}

    def find_box(self) -> None:
        self.cut = {pair for pair in self.cut if "relay" not in pair}

    def kill_box(self) -> None:
        """Gone without a word. Call inside a drop of its sockets."""
        self.lose_box()
        box, self.box = self.box, None
        stopper = threading.Thread(target=box.stop, daemon=True)
        stopper.start()
        self._stoppers.append(stopper)

    def split(self, *left: str) -> None:
        self.cut |= {
            frozenset((a, b)) for a in left for b in NAMES if b not in left
        }

    def heal(self) -> None:
        self.cut = {pair for pair in self.cut if "relay" in pair}

    def close(self) -> None:
        if self.wire is not None:
            self.wire.close()
        if self.box is not None:
            self.box.stop()
        for stopper in self._stoppers:
            stopper.join(20.0)


class Device:
    def __init__(self, world: World, tmp: Path, name: str, order: tuple[str, ...], ports) -> None:
        peers = tuple(
            PeerConfig(other, other, address=f"127.0.0.1:{ports[other]}", perm=order.index(other))
            for other in order
            if other != name
        )
        config = DaemonConfig(
            device_id=name,
            token=TOKEN,
            e2e_key=KEY,
            perm=order.index(name),
            port=ports[name],
            peers=peers,
            relay=RelayConfig(f"127.0.0.1:{world.port}"),
            state_dir=str(tmp / name),
            heartbeat=0.2,
            missed_pongs=1,
            probe_timeout=0.5,
            debounce=0.5,
            reconnect_delay=0.05,
            connect_timeout=1.0,
            poll_interval=0.01,
        )
        self.name = name
        self.node = Node(config.to_mesh_config(), can_reach=world.can_reach)
        self.clip = FakeClipboard()
        self.daemon = ClipboardDaemon(
            config, clipboard=self.clip, transport=MeshStateTransport(self.node)
        )


@contextmanager
def group(
    tmp: Path, order: tuple[str, ...] = NAMES, through_wire: bool = False
) -> Iterator[tuple[World, dict, list]]:
    """The box and three devices, all on the box. ``order`` is who takes over first."""
    world = World(through_wire)
    world.start_box()
    ports = {name: free_port() for name in NAMES}
    devices = {name: Device(world, tmp, name, order, ports) for name in NAMES}
    daemons = [devices[name].daemon for name in NAMES]
    try:
        for daemon in daemons:
            daemon.connect()
        assert pump(daemons, lambda: all_on(world, devices, "relay")), hubs(devices)
        yield world, devices, daemons
    finally:
        for daemon in daemons:
            daemon.close()
        world.close()


def hubs(devices) -> dict:
    return {name: (d.node.hub_id, d.node.connected) for name, d in devices.items()}


def all_on(world: World, devices, hub: str) -> bool:
    """One hub: every device is connected to ``hub`` and no other device is one."""
    if not all(d.node.hub_id == hub and d.node.connected for d in devices.values()):
        return False
    if any(d.node.is_hub != (d.name == hub) for d in devices.values()):
        return False
    return hub != "relay" or world.box.online_ids("default") >= set(NAMES)


def others(devices, name: str) -> list:
    return [d for n, d in devices.items() if n != name]


@pytest.mark.parametrize("next_hub", NAMES)
@pytest.mark.parametrize("reached", ["nobody", "one receiver"])
def test_a_hub_that_dies_mid_transfer_loses_nothing_and_repeats_nothing(
    tmp_path: Path, next_hub: str, reached: str
) -> None:
    order = (next_hub, *[n for n in NAMES if n != next_hub])
    with group(tmp_path, order) as (world, devices, daemons):
        laptop, phone, tablet = (devices[n] for n in NAMES)
        cut_off = ["tablet"] if reached == "one receiver" else list(NAMES)
        listening = reached == "nobody"
        socks = [
            s for s in hub_sockets(world.box, *cut_off)
            if listening or s not in list(world.box._server.sockets)
        ]
        with network_drop(socks):
            laptop.clip.set_payload(PICTURE)
            if reached == "one receiver":
                assert pump(daemons, lambda: phone.clip.payload == PICTURE)
            else:
                settle(daemons, 0.5)
                assert phone.clip.payload is None
            assert tablet.clip.payload is None
            with network_drop(hub_sockets(world.box, *NAMES)):
                world.kill_box()
                assert pump(
                    daemons,
                    lambda: phone.clip.payload == PICTURE and tablet.clip.payload == PICTURE
                    and all_on(world, devices, next_hub),
                    timeout=30.0,
                ), hubs(devices)
        settle(daemons)

        assert phone.clip.writes == [PICTURE]
        assert tablet.clip.writes == [PICTURE]
        assert laptop.clip.writes == []
        assert laptop.clip.payload == PICTURE
        assert all_on(world, devices, next_hub), hubs(devices)


@pytest.mark.parametrize("way", ["up", "down"], ids=["while uploading", "while downloading"])
def test_a_hub_that_dies_with_the_picture_half_way_across(tmp_path: Path, way: str) -> None:
    """Part of the message has arrived, the rest never does."""
    order = ("phone", "laptop", "tablet")
    with group(tmp_path, order, through_wire=True) as (world, devices, daemons):
        laptop, phone, tablet = (devices[n] for n in NAMES)
        before = world.wire.passed[way]
        world.wire.arm(way, after=1_000_000)  # the frame is about 3.6 million bytes
        laptop.clip.set_payload(PICTURE)
        assert pump(daemons, world.wire.cut.is_set), world.wire.passed
        assert 1_000_000 <= world.wire.passed[way] - before < 1_200_000
        assert phone.clip.payload is None and tablet.clip.payload is None
        world.kill_box()

        assert pump(
            daemons,
            lambda: phone.clip.payload == PICTURE and tablet.clip.payload == PICTURE
            and all_on(world, devices, "phone"),
            timeout=30.0,
        ), hubs(devices)
        settle(daemons)

        assert phone.clip.writes == [PICTURE]
        assert tablet.clip.writes == [PICTURE]
        assert laptop.clip.writes == []
        assert all_on(world, devices, "phone"), hubs(devices)


@pytest.mark.parametrize("comes_back", ["restarted and empty", "with its old clip"])
def test_the_hub_comes_back_and_the_newest_clip_wins(tmp_path: Path, comes_back: str) -> None:
    old, new = text_payload("copied while the hub was there"), text_payload("copied while it was gone")
    with group(tmp_path) as (world, devices, daemons):
        laptop, phone, tablet = (devices[n] for n in NAMES)
        laptop.clip.set_payload(old)
        assert pump(daemons, lambda: phone.clip.payload == old and tablet.clip.payload == old)

        with network_drop(hub_sockets(world.box, *NAMES)):
            if comes_back == "restarted and empty":
                world.kill_box()
            else:
                world.lose_box()  # it keeps running, with "old" in memory
            assert pump(daemons, lambda: all_on(world, devices, "laptop"), timeout=30.0), hubs(devices)
            phone.clip.set_payload(new)
            assert pump(daemons, lambda: laptop.clip.payload == new and tablet.clip.payload == new)

        if comes_back == "restarted and empty":
            world.start_box()
        else:
            world.find_box()
        assert pump(daemons, lambda: all_on(world, devices, "relay"), timeout=30.0), hubs(devices)
        settle(daemons)

        assert laptop.clip.writes == [new]
        assert phone.clip.writes == [old]
        assert tablet.clip.writes == [old, new]
        assert [d.clip.payload for d in devices.values()] == [new, new, new]
        assert all_on(world, devices, "relay"), hubs(devices)

        # What the hub now holds: a device that joins gets the newest clip.
        joiner = Node(
            DaemonConfig(
                device_id="desk",
                token=TOKEN,
                e2e_key=KEY,
                will_hub=False,
                port=free_port(),
                relay=RelayConfig(f"127.0.0.1:{world.port}"),
                state_dir=str(tmp_path / "desk"),
            ).to_mesh_config()
        )
        clip = FakeClipboard()
        desk = ClipboardDaemon(
            DaemonConfig(device_id="desk", token=TOKEN, poll_interval=0.01),
            clipboard=clip,
            transport=MeshStateTransport(joiner),
        )
        try:
            desk.connect()
            assert pump([desk, *daemons], lambda: clip.payload == new)
            assert clip.writes == [new]
        finally:
            desk.close()


@pytest.mark.parametrize("box_returns", [True, False], ids=["box back", "box stays dead"])
@pytest.mark.parametrize("newer_side", ["laptop", "phone"])
def test_two_halves_that_each_copied_end_on_one_hub_with_the_newest_clip(
    tmp_path: Path, newer_side: str, box_returns: bool
) -> None:
    """No split brain: the laptop alone and the phone with the tablet, then joined."""
    order = ("phone", "tablet", "laptop")
    older = text_payload("copied first, on one side")
    newer = text_payload("copied second, on the other side")
    with group(tmp_path, order) as (world, devices, daemons):
        laptop, phone, tablet = (devices[n] for n in NAMES)
        with network_drop(hub_sockets(world.box, *NAMES)):
            world.split("laptop")
            world.kill_box()
            assert pump(
                daemons,
                lambda: laptop.node.is_hub and phone.node.is_hub
                and tablet.node.hub_id == "phone" and tablet.node.connected,
                timeout=30.0,
            ), hubs(devices)

            first, second = (phone, laptop) if newer_side == "laptop" else (laptop, phone)
            first.clip.set_payload(older)
            settle(daemons, 1.0)
            second.clip.set_payload(newer)
            settle(daemons, 1.0)
            assert laptop.clip.payload != phone.clip.payload  # really two halves

        if box_returns:
            world.start_box()
        world.heal()
        final_hub = "relay" if box_returns else "phone"
        assert pump(
            daemons,
            lambda: all_on(world, devices, final_hub)
            and all(d.clip.payload == newer for d in devices.values()),
            timeout=30.0,
        ), (hubs(devices), {n: d.clip.payload for n, d in devices.items()})
        settle(daemons)

        assert all(d.clip.payload == newer for d in devices.values())
        # The half that already had the newest clip never sees the older one.
        newer_half = [laptop] if newer_side == "laptop" else [phone, tablet]
        for device in newer_half:
            assert older not in device.clip.writes, device.name
        for device in devices.values():
            assert device.clip.writes.count(newer) == (0 if device.name == newer_side else 1)
        assert all_on(world, devices, final_hub), hubs(devices)
