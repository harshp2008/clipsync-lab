"""The incoming-status item's cases that PR #6 had only with fakes (2026-12-31).

Real daemons with fake clipboards on a real hub in this process, with the frame and state caps
a real laptop daemon uses (``DaemonConfig.mesh_config``: room for a 16,000,000-byte image), not
meshcore's 8 MiB defaults:

* a big image near the cap: 15,000,000 bytes, a frame of tens of MB on the wire;
* timed out over the hub: the frame stalls on its way, the entry times out, then arrives late;
* three images copied one after the other on one sender: one id each, increasing order.

The separate-process version of every case is ``scripts/incoming_feed_live_check.py``.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

import clipsync.incoming as incoming_module
from clipsync.clipboard import FakeClipboard
from clipsync.config import DaemonConfig
from clipsync.daemon import ClipboardDaemon
from clipsync.imagefit import mesh_frame_bytes, mesh_state_payload_bytes
from clipsync.incoming_reader import TileBoard
from clipsync.protocol import image_payload
from clipsync.rules import Rules
from clipsync.state_transport import MeshStateTransport
from meshcore.config import GroupConfig, MeshConfig, RelayConfig
from meshcore.hub import HubServer
from meshcore.messages import STATE_MAGIC
from meshcore.node import Node
from meshcore.status import KnownDevices
from tests.ports import free_port
from tests.test_incoming_feed import _collect, _wait_coming_ready
from tests.test_status_routing import KEY, TOKEN, Group

PNG = b"\x89PNG\r\n\x1a\n"


class RealCapsGroup(Group):
    """``Group``, but the hub and the nodes have the caps of a real laptop daemon."""

    def __init__(self, tmp_path: Path, names=("laptop", "phone")) -> None:  # noqa: D107
        self.tmp = tmp_path
        self.hub = HubServer(
            groups=(GroupConfig("g", TOKEN),), host="127.0.0.1", port=0,
            known_by_group={"g": KnownDevices(tmp_path / "hub-known.json")},
            hub_role="relay", status_id="relay", status_name="TV box",
            max_frame_bytes=mesh_frame_bytes(),
        )
        self.hub.start()
        self.names = list(names)
        self.nodes, self.clips, self.daemons = {}, {}, {}
        self.dropped_rule = {n: 0 for n in names}
        self.dropped_paused = {n: 0 for n in names}
        for name in names:
            node = Node(
                MeshConfig(
                    device_id=name, name=name.title(), group_id="g", token=TOKEN, e2e_key=KEY,
                    kind=name if name in ("laptop", "phone") else None,
                    relay=RelayConfig(address=f"127.0.0.1:{self.hub.port}"),
                    bind="127.0.0.1", port=free_port(), heartbeat=0.2, debounce=0.2,
                    state_dir=str(tmp_path / name),
                    max_state_payload_bytes=mesh_state_payload_bytes(),
                    max_frame_bytes=mesh_frame_bytes(),
                )
            )
            clip = FakeClipboard()
            daemon = ClipboardDaemon(
                DaemonConfig(device_id=name, token=TOKEN, name=name.title()),
                clipboard=clip,
                transport=MeshStateTransport(node),
                rules=Rules(tmp_path / name / "clipsync-rules.json"),
            )
            daemon.connect()
            self.nodes[name], self.clips[name], self.daemons[name] = node, clip, daemon


@pytest.fixture()
def big(tmp_path: Path):
    group = RealCapsGroup(tmp_path)
    try:
        group.ready()
        yield group
    finally:
        group.close()


def _noise(size: int) -> bytes:
    """A PNG-looking image that does not compress (the pipeline does not try to anyway)."""
    return PNG + os.urandom(size - len(PNG))


def test_a_big_image_near_the_cap_goes_through_every_state(big: RealCapsGroup) -> None:
    _wait_coming_ready(big)
    sizes: list[int] = []
    link = big.nodes["phone"]._link  # noqa: SLF001
    real = link.send
    link.send = lambda frame: (
        sizes.append(len(frame)) if bytes(frame).startswith(STATE_MAGIC) else None, real(frame)
    )[1]
    sub = big.daemons["laptop"].open_subscription()
    data = _noise(15_000_000)
    big.clips["phone"].set_payload(image_payload(data, "image/png"))
    events: list[dict] = []
    _collect(big, sub, lambda ev: any(e["state"] in ("arrived", "failed") for e in ev), events)
    sub.close()
    assert [e["state"] for e in events] == ["sending", "forwarding", "writing", "arrived"]
    wire = events[0]["wire_bytes"]
    assert wire == sizes[0] and wire > 25_000_000, "tens of MB on the wire"
    # The waits scale with the size (design section 5): 30 s + 8 s per MB while sending,
    # 15 s + 4 s per MB while the hub forwards. Allow a few ms for the clock between fields.
    sending, forwarding = events[0], events[1]
    assert abs((sending["deadline"] - sending["updated"]) - (30_000 + 8 * wire / 1000)) < 50
    assert abs((forwarding["deadline"] - forwarding["updated"]) - (15_000 + 4 * wire / 1000)) < 50
    assert events[2]["size"] == len(data) and events[2]["kind"] == "image"
    assert big.clips["laptop"].payload.data == data
    board = TileBoard()
    board.snapshot({"features": {"incoming": 1}, "session": events[0]["session"], "incoming": []})
    for e in events:
        board.event(e)
    (tile,) = board.tiles.values()
    assert tile.history == ["sending", "forwarding", "writing", "arrived"]


def test_a_stalled_frame_times_out_over_the_hub_then_arrives_late(big: RealCapsGroup, monkeypatch) -> None:
    monkeypatch.setattr(incoming_module, "SENDING_BASE_S", 0.4)
    monkeypatch.setattr(incoming_module, "SENDING_PER_MB_S", 0.0)
    _wait_coming_ready(big)
    held: list[bytes] = []
    link = big.nodes["phone"]._link  # noqa: SLF001
    real = link.send
    link.send = lambda frame: held.append(bytes(frame)) if bytes(frame).startswith(STATE_MAGIC) else real(frame)
    sub = big.daemons["laptop"].open_subscription()
    big.clips["phone"].set_payload(image_payload(_noise(1_000_000), "image/png"))
    events: list[dict] = []
    _collect(big, sub, lambda ev: any(e["state"] == "timed_out" for e in ev), events)
    assert [e["state"] for e in events] == ["sending", "timed_out"]
    assert events[-1]["reason"] == "no_frame" and events[-1]["deadline"] is None
    # The upload gets through after all (a slow link, a resend): the same tile comes back.
    link.send = real
    real(held[0])
    _collect(big, sub, lambda ev: any(e["state"] == "arrived" for e in ev), events)
    sub.close()
    assert [e["state"] for e in events] == ["sending", "timed_out", "forwarding", "writing", "arrived"]
    assert len({e["id"] for e in events}) == 1
    assert events[-1]["late"] is True


def test_three_images_from_one_sender_keep_their_order(big: RealCapsGroup) -> None:
    _wait_coming_ready(big)
    sub = big.daemons["laptop"].open_subscription()
    events: list[dict] = []
    sent: list[str] = []
    for n in range(3):
        big.clips["phone"].set_payload(image_payload(_noise(400_000 + n), "image/png"))
        _collect(big, sub, lambda ev, n=n: sum(e["state"] in ("arrived", "failed") for e in ev) > n, events)
        version = big.nodes["phone"].get_state_version("clipboard")
        sent.append(f"{version.wall_ms}.{version.counter}.{version.author}")
    sub.close()
    firsts: dict[str, dict] = {}
    for e in events:
        firsts.setdefault(e["id"], e)
    assert list(firsts) == sent
    orders = [firsts[i]["order"] for i in sent]
    assert orders == sorted(orders) and len(set(map(tuple, orders))) == 3
    assert [e["state"] for e in events if e["state"] in ("arrived", "failed")] == ["arrived"] * 3
