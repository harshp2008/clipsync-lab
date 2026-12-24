"""B68: a starting laptop daemon put its old clipboard over the group's newest clip.

Example: a clip is copied on the phone, then the laptop daemon restarts. The laptop sent
the old text that was still on its own clipboard, with a new time, so it replaced the
phone's clip everywhere (18 of 20 starts in a local test on 2026-12-23). Now the hub's clip
wins, and the laptop's own clipboard is sent only after it changes.
"""

from __future__ import annotations

import asyncio
import time
from pathlib import Path

import pytest

from clipsync.clipboard import FakeClipboard
from clipsync.config import DaemonConfig
from clipsync.daemon import ClipboardDaemon
from clipsync.engine import SyncEngine
from clipsync.protocol import ClipMessage, ClipPayload, encode_frame, text_payload as text
from clipsync.rules import Rules
from clipsync.state_transport import MeshStateTransport
from meshcore.config import MeshConfig, RelayConfig
from meshcore.hub import HubServer
from meshcore.node import Node

TOKEN = "startup-clipboard-test-token"
STARTS = 20


def wait_until(predicate, timeout: float = 6.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return bool(predicate())


# -- with a real hub ------------------------------------------------------------


class DistantHub(HubServer):
    """Every message to a device takes 30 ms, as over a tailnet, so the first look at the
    laptop's clipboard always comes before the hub's clip."""

    async def _client_sender(self, ws, queue):
        delayed: asyncio.Queue = asyncio.Queue()

        async def travel() -> None:
            while True:
                message = await queue.get()
                await asyncio.sleep(0.03)
                delayed.put_nowait(message)

        task = asyncio.create_task(travel())
        try:
            await super()._client_sender(ws, delayed)
        finally:
            task.cancel()


@pytest.fixture()
def hub():
    server = DistantHub(token=TOKEN, port=0)
    server.start()
    yield server
    server.stop()


class Laptop:
    """A daemon with its own clipboard, polled by the test (the loop of ``run``)."""

    def __init__(self, device_id: str, port: int, state_dir: Path, clipboard: str | None,
                 network: bool) -> None:
        self.clipboard = FakeClipboard(text(clipboard) if clipboard is not None else None)
        self.network = network
        self.node = Node(
            can_reach=lambda _own, _other: self.network,
            config=MeshConfig(
                device_id=device_id,
                name=device_id,
                token=TOKEN,
                bind="127.0.0.1",
                port=0,
                relay=RelayConfig(f"127.0.0.1:{port}"),
                state_dir=str(state_dir),
                heartbeat=0.2,
                probe_timeout=1.0,
                debounce=0.2,
            )
        )
        self.daemon = ClipboardDaemon(
            DaemonConfig(device_id=device_id, token=TOKEN),
            clipboard=self.clipboard,
            transport=MeshStateTransport(self.node),
        )
        self.daemon.connect()

    def poll_for(self, seconds: float) -> None:
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            self.daemon.poll_once()
            time.sleep(0.02)

    def poll_until(self, predicate, timeout: float = 6.0) -> bool:
        def step() -> bool:
            self.daemon.poll_once()
            return predicate()

        return wait_until(step, timeout)

    @property
    def shows(self) -> str | None:
        payload = self.clipboard.payload
        return payload.text if payload is not None else None


@pytest.fixture()
def laptop(tmp_path: Path):
    running: list[Laptop] = []

    def make(device_id: str, port: int, clipboard: str | None, network: bool = True) -> Laptop:
        device = Laptop(device_id, port, tmp_path / device_id, clipboard, network)
        running.append(device)
        return device

    yield make
    for device in running:
        device.daemon.close()


def test_b68_the_groups_newest_clip_survives_every_start_of_a_laptop(hub, laptop) -> None:
    phone = laptop("phone", hub.port, None)
    assert phone.poll_until(lambda: phone.node.connected)
    for start in range(STARTS):
        newest = f"copied on the phone, {start}"
        phone.clipboard.set_payload(text(newest))
        phone.poll_for(0.1)
        starting = laptop("laptop", hub.port, "old text on the laptop")
        assert starting.poll_until(lambda: starting.shows == newest), start
        starting.poll_for(0.2)
        phone.poll_for(0.1)
        assert (starting.shows, phone.shows) == (newest, newest), start
        starting.daemon.close()


def test_the_laptops_clipboard_is_sent_once_it_changes(hub, laptop) -> None:
    phone = laptop("phone", hub.port, None)
    assert phone.poll_until(lambda: phone.node.connected)
    phone.clipboard.set_payload(text("from the phone"))
    phone.poll_for(0.1)
    starting = laptop("laptop", hub.port, "old text")
    assert starting.poll_until(lambda: starting.shows == "from the phone")
    starting.clipboard.set_payload(text("copied now"))
    starting.poll_for(0.1)
    assert phone.poll_until(lambda: phone.shows == "copied now")


def test_a_hub_without_a_clip_still_gets_the_laptops(hub, laptop) -> None:
    """After the box restarted, its memory is empty and a starting laptop fills it."""
    phone = laptop("phone", hub.port, None)
    assert phone.poll_until(lambda: phone.node.connected)
    starting = laptop("laptop", hub.port, "on the laptop")
    starting.poll_for(0.5)
    assert phone.poll_until(lambda: phone.shows == "on the laptop")


def test_a_laptop_that_starts_offline_does_not_overwrite_the_hub_later(hub, laptop) -> None:
    """Started before the network was up: it is its own hub at first, then finds the box."""
    phone = laptop("phone", hub.port, None)
    assert phone.poll_until(lambda: phone.node.connected)
    phone.clipboard.set_payload(text("from the phone"))
    phone.poll_for(0.1)
    starting = laptop("laptop", hub.port, "old text", network=False)
    assert starting.poll_until(lambda: starting.node.is_hub)
    starting.poll_for(0.2)
    starting.network = True
    assert starting.poll_until(lambda: starting.node.hub_id == "relay")
    assert starting.poll_until(lambda: starting.shows == "from the phone")
    phone.poll_for(0.3)
    assert phone.shows == "from the phone"


def test_a_copy_made_offline_after_the_start_is_sent_later(hub, laptop) -> None:
    phone = laptop("phone", hub.port, None)
    assert phone.poll_until(lambda: phone.node.connected)
    phone.clipboard.set_payload(text("from the phone"))
    phone.poll_for(0.1)
    starting = laptop("laptop", hub.port, "old text", network=False)
    assert starting.poll_until(lambda: starting.node.is_hub)
    starting.poll_for(0.1)
    starting.clipboard.set_payload(text("copied offline"))
    starting.poll_for(0.1)
    starting.network = True
    assert starting.poll_until(lambda: starting.node.hub_id == "relay")
    assert phone.poll_until(lambda: phone.shows == "copied offline")
    starting.poll_for(0.2)
    assert starting.shows == "copied offline"


# -- the engine alone -----------------------------------------------------------


class AskedTransport:
    """A transport that knows whether the group has a clip, once ``holds`` is set."""

    connected = True

    def __init__(self) -> None:
        self.holds: bool | None = None
        self.sent: list[bytes] = []
        self.inbox: list[bytes] = []

    def group_has_clip(self) -> bool | None:
        return self.holds

    def send(self, frame: bytes) -> None:
        self.sent.append(frame)

    def recv(self) -> list[bytes]:
        frames, self.inbox = self.inbox, []
        return frames


def engine(clipboard: FakeClipboard, transport: AskedTransport, **options) -> SyncEngine:
    return SyncEngine("laptop", clipboard, transport, **options)  # type: ignore[arg-type]


def from_phone(value: str) -> bytes:
    return encode_frame(ClipMessage(origin="phone", seq=1, payload=text(value)))


def test_nothing_is_sent_until_the_hub_has_answered() -> None:
    clipboard, transport = FakeClipboard(text("old")), AskedTransport()
    sync = engine(clipboard, transport)
    for _ in range(5):
        sync.poll_once()
    assert transport.sent == []
    transport.holds = False
    sync.poll_once()
    sync.poll_once()
    assert len(transport.sent) == 1


def test_a_held_clip_that_is_not_for_this_device_still_wins() -> None:
    """The laptop's own clip from before the restart: nothing to apply, nothing to send."""
    clipboard, transport = FakeClipboard(text("old")), AskedTransport()
    sync = engine(clipboard, transport)
    sync.poll_once()
    transport.holds = True
    stats = sync.poll_once()
    assert stats.suppressed == 1
    transport.holds = False  # whatever comes later
    sync.poll_once()
    assert transport.sent == [] and clipboard.payload == text("old")


def test_a_copy_made_while_waiting_is_sent_and_the_old_one_is_not() -> None:
    clipboard, transport = FakeClipboard(text("old")), AskedTransport()
    sync = engine(clipboard, transport)
    sync.poll_once()
    clipboard.set_payload(text("copied after the start"))
    sync.poll_once()
    transport.holds = False
    sync.poll_once()
    assert len(transport.sent) == 1
    assert b"copied after the start" in transport.sent[0]


def test_the_first_copy_after_an_empty_clipboard_is_a_new_copy() -> None:
    clipboard, transport = FakeClipboard(None), AskedTransport()
    sync = engine(clipboard, transport)
    sync.poll_once()
    clipboard.set_payload(text("copied after the start"))
    sync.poll_once()
    assert len(transport.sent) == 1


@pytest.mark.parametrize("mode", ["exact", "memory", "off"])
def test_the_rule_does_not_depend_on_the_recopy_mode(mode: str) -> None:
    clipboard, transport = FakeClipboard(text("old")), AskedTransport()
    sync = engine(clipboard, transport, repeat_suppression=mode)
    sync.poll_once()
    transport.inbox.append(from_phone("newest"))
    transport.holds = True
    sync.poll_once()
    sync.poll_once()
    assert transport.sent == [] and clipboard.payload == text("newest")


def test_a_failed_write_of_the_hubs_clip_does_not_bring_the_old_one_back() -> None:
    """The first read then still finds the old clipboard: not a newer copy (B66)."""

    class FailsOnce(FakeClipboard):
        failures = 1

        def write(self, payload: ClipPayload) -> None:
            if self.failures:
                self.failures -= 1
                raise OSError("clipboard is busy")
            super().write(payload)

    now = [100.0]
    clipboard, transport = FailsOnce(text("old")), AskedTransport()
    sync = engine(clipboard, transport, monotonic=lambda: now[0])
    transport.inbox.append(from_phone("newest"))
    transport.holds = True
    sync.poll_once()
    now[0] += 2.0
    sync.poll_once()
    assert clipboard.payload == text("newest") and transport.sent == []


def test_a_pause_while_waiting_forgets_the_old_clipboard() -> None:
    clipboard, transport, rules = FakeClipboard(text("old")), AskedTransport(), Rules()
    sync = engine(clipboard, transport, rules=rules)
    sync.poll_once()
    rules.set_paused(True)
    sync.poll_once()
    rules.set_paused(False)
    transport.holds = False
    sync.poll_once()
    assert transport.sent == []


def test_send_now_sends_it_anyway() -> None:
    clipboard, transport = FakeClipboard(text("old")), AskedTransport()
    sync = engine(clipboard, transport)
    sync.poll_once()
    assert sync.send_now() == "sent"
    transport.holds = False
    sync.poll_once()
    assert len(transport.sent) == 1
