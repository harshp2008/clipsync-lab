"""Failback without the 30 s wait when a device is alone on its own hub (2026-12-24).

Example: the laptop lost the network for more than a minute, so it made itself the hub.
Nobody else was attached to it. When the network came back it still waited the 30 s
debounce before it went back to the box, so a clip took 37 to 38 s (2026-12-23 record).
With nobody attached there is nobody to protect from a flapping hub, so it goes back at
the next check. A device attached to it keeps the full wait.
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from meshcore.config import MeshConfig, PeerConfig, RelayConfig
from meshcore.coordination import HubTracker
from meshcore.election import ALONE_CHECK_S, Election
from meshcore.hub import HubServer
from meshcore.messages import Hello
from meshcore.node import Node

TOKEN = "failback-alone-test-token"


# -- the tracker ----------------------------------------------------------------


def test_immediate_switches_at_once() -> None:
    now = [0.0]
    tracker = HubTracker(lambda: now[0], debounce=30.0)
    tracker.observe("laptop")
    tracker.observe("relay", immediate=True)
    assert tracker.current_hub == "relay"


def test_without_immediate_the_debounce_still_applies() -> None:
    now = [0.0]
    tracker = HubTracker(lambda: now[0], debounce=30.0)
    tracker.observe("laptop")
    tracker.observe("relay")
    now[0] = 29.9
    tracker.observe("relay")
    assert tracker.current_hub == "laptop"
    now[0] = 30.0
    tracker.observe("relay")
    assert tracker.current_hub == "relay"


def test_immediate_for_the_current_hub_changes_nothing() -> None:
    now = [0.0]
    tracker = HubTracker(lambda: now[0], debounce=30.0)
    tracker.observe("laptop")
    tracker.observe("relay")  # pending
    tracker.observe("laptop", immediate=True)
    now[0] = 31.0
    tracker.observe("laptop")
    assert tracker.current_hub == "laptop"


# -- the election ---------------------------------------------------------------


class World:
    """Who answers a ping, a fake clock, and whether the laptop's hub has company."""

    def __init__(self) -> None:
        self.now = 0.0
        self.reachable = {"laptop"}
        self.alone: object = True
        self.asked = 0

    def ping(self, device_id: str, _timeout: float) -> bool:
        return device_id in self.reachable

    def is_alone(self) -> bool:
        self.asked += 1
        if isinstance(self.alone, BaseException):
            raise self.alone
        return bool(self.alone)


def election(world: World, *, with_alone: bool = True) -> Election:
    return Election(
        Hello(device_id="laptop", name="laptop", will_hub=True),
        [Hello(device_id="relay", name="relay", will_hub=True)],
        ping=world.ping,
        clock=lambda: world.now,
        missed_pongs=1,
        debounce=30.0,
        preferred_id="relay",
        alone=world.is_alone if with_alone else None,
    )


def own_hub(world: World, *, with_alone: bool = True) -> Election:
    """An election that made the laptop its own hub (the box did not answer)."""
    driver = election(world, with_alone=with_alone)
    driver.run_once()
    assert driver.current_hub == "laptop"
    return driver


def test_alone_on_its_own_hub_it_goes_back_at_the_first_check() -> None:
    world = World()
    driver = own_hub(world)
    world.reachable.add("relay")
    world.now += 10.0
    driver.run_once()
    assert driver.current_hub == "relay"


def test_with_a_device_attached_it_keeps_the_30_s_wait() -> None:
    world = World()
    driver = own_hub(world)
    world.alone = False
    world.reachable.add("relay")
    for _ in range(3):
        world.now += 10.0
        driver.run_once()
        assert driver.current_hub == "laptop"
    world.now += 20.0  # 30 s after the box was first seen again
    driver.run_once()
    assert driver.current_hub == "relay"


def test_a_device_that_attaches_during_the_wait_restores_it() -> None:
    world = World()
    driver = own_hub(world)
    world.alone = False
    world.reachable.add("relay")
    world.now += 10.0
    driver.run_once()
    assert driver.current_hub == "laptop"
    world.alone = True  # it left again
    world.now += 10.0
    driver.run_once()
    assert driver.current_hub == "relay"


def test_an_error_asking_counts_as_not_alone() -> None:
    world = World()
    driver = own_hub(world)
    world.alone = RuntimeError("hub stopping")
    world.reachable.add("relay")
    world.now += 10.0
    driver.run_once()
    assert driver.current_hub == "laptop"


def test_no_callback_keeps_the_old_behaviour() -> None:
    world = World()
    driver = own_hub(world, with_alone=False)
    world.reachable.add("relay")
    world.now += 10.0
    driver.run_once()
    assert driver.current_hub == "laptop"


def test_leaving_the_box_for_its_own_hub_still_waits() -> None:
    """Only leaving one's own hub is quick; falling over to it keeps the debounce."""
    world = World()
    world.reachable.add("relay")
    driver = election(world)
    driver.run_once()
    assert driver.current_hub == "relay"
    world.reachable.discard("relay")
    for _ in range(2):
        world.now += 10.0
        driver.run_once()
        assert driver.current_hub == "relay"
    assert world.asked == 0
    world.now += 30.0
    driver.run_once()
    assert driver.current_hub == "laptop"


def test_staying_on_its_own_hub_does_not_ask() -> None:
    world = World()
    driver = own_hub(world)
    for _ in range(3):
        world.now += 10.0
        driver.run_once()
    assert driver.current_hub == "laptop"
    assert world.asked == 0


def test_alone_on_its_own_hub_it_checks_more_often() -> None:
    world = World()
    driver = own_hub(world)
    driver._heartbeat = 10.0
    assert driver.next_wait() == ALONE_CHECK_S
    world.alone = False
    assert driver.next_wait() == 10.0
    world.alone = RuntimeError("hub stopping")
    assert driver.next_wait() == 10.0


def test_on_another_hub_it_checks_at_the_heartbeat() -> None:
    world = World()
    world.reachable.add("relay")
    driver = election(world)
    driver._heartbeat = 10.0
    driver.run_once()
    assert driver.current_hub == "relay"
    assert driver.next_wait() == 10.0
    assert world.asked == 0


def test_a_short_heartbeat_is_kept() -> None:
    world = World()
    driver = own_hub(world)
    driver._heartbeat = 0.5
    assert driver.next_wait() == 0.5


# -- real nodes -----------------------------------------------------------------


def wait_until(predicate, timeout: float = 6.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return bool(predicate())


@pytest.fixture()
def box():
    server = HubServer(token=TOKEN, port=0)
    server.start()
    yield server
    server.stop()


DEBOUNCE = 3.0


class Network:
    def __init__(self) -> None:
        self.box_reachable = False

    def can_reach(self, _own: str, other: str) -> bool:
        return other != "relay" or self.box_reachable


@pytest.fixture()
def nodes(box, tmp_path: Path):
    started: list[Node] = []

    def make(device_id: str, network: Network, **overrides) -> Node:
        settings = dict(
            bind="127.0.0.1",
            port=0,
            relay=RelayConfig(f"127.0.0.1:{box.port}"),
            heartbeat=0.2,
            missed_pongs=1,
            probe_timeout=1.0,
            debounce=DEBOUNCE,
        )
        settings.update(overrides)
        node = Node(
            MeshConfig(
                device_id=device_id,
                name=device_id,
                token=TOKEN,
                state_dir=str(tmp_path / device_id),
                **settings,
            ),
            can_reach=network.can_reach,
        )
        started.append(node)
        node.start()
        return node

    yield make
    for node in started:
        node.stop()


def test_a_laptop_alone_on_its_own_hub_is_back_on_the_box_before_the_debounce(nodes) -> None:
    network = Network()
    laptop = nodes("laptop", network)
    assert wait_until(lambda: laptop.is_hub)
    network.box_reachable = True
    back = time.monotonic()
    assert wait_until(lambda: laptop.hub_id == "relay" and laptop.connected, DEBOUNCE)
    assert time.monotonic() - back < DEBOUNCE / 2


def test_a_laptop_with_a_phone_attached_waits_the_debounce(nodes) -> None:
    network = Network()
    laptop = nodes("laptop", network)
    assert wait_until(lambda: laptop.is_hub)
    phone = nodes(
        "phone",
        network,
        will_hub=False,
        peers=(PeerConfig("laptop", "laptop", address=f"127.0.0.1:{laptop._hub.port}"),),
    )
    assert wait_until(lambda: phone.hub_id == "laptop" and phone.connected)
    assert wait_until(lambda: "phone" in laptop._hub.online_ids(laptop.group_id))
    network.box_reachable = True
    back = time.monotonic()
    time.sleep(DEBOUNCE / 2)
    assert laptop.is_hub and laptop.hub_id == "laptop"
    assert wait_until(lambda: laptop.hub_id == "relay", DEBOUNCE + 3.0)
    assert time.monotonic() - back >= DEBOUNCE - 0.3


def test_with_the_default_heartbeat_a_lone_laptop_is_back_within_a_few_seconds(nodes) -> None:
    """The 2026-12-23 measurement: 37 to 38 s after a drop of more than a minute."""
    network = Network()
    laptop = nodes("laptop", network, heartbeat=10.0)
    assert wait_until(lambda: laptop.is_hub)
    time.sleep(0.5)  # the loop is waiting for its next check now
    network.box_reachable = True
    back = time.monotonic()
    assert wait_until(lambda: laptop.hub_id == "relay" and laptop.connected, 8.0)
    assert time.monotonic() - back < ALONE_CHECK_S + 2.0
