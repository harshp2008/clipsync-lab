"""B81: a Link with an ``on_payload`` callback must not also keep every frame.

The Node gives every received frame to its callback and never calls ``Link.recv()``,
so before the fix each member held every clip it had received (images included) in
``Link._inbox`` until the link closed: memory that grew with every clip.
"""

from __future__ import annotations

import time

from meshcore.coordination import StateVersion
from meshcore.hub import HubServer
from meshcore.link import Link
from meshcore.messages import Hello, encode_state_frame, encode_state_sync


def _wait(pred, timeout: float = 5.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.01)
    return pred()


def _link(url: str, device: str, on_payload=None) -> Link:
    link = Link(
        url,
        "tok-b81",
        hello=Hello(device_id=device, name=device, group_id="default"),
        on_payload=on_payload,
        reconnect=False,
    )
    link.connect()
    link.send_control(encode_state_sync())
    return link


def _send_clips(url: str, receiver: Link, count: int, size: int) -> None:
    sender = _link(url, "tx")
    try:
        assert _wait(lambda: receiver.connected and sender.connected)
        time.sleep(0.2)  # the hub has the receiver's state_sync
        base = int(time.time() * 1000)
        for i in range(count):
            frame = encode_state_frame(
                "clipboard", StateVersion(base + i, 0, "tx"), bytes([i % 256]) * size
            )
            sender.send(frame)
    finally:
        time.sleep(0.3)
        sender.close()


def test_callback_link_keeps_no_frames() -> None:
    got: list[int] = []
    with HubServer(token="tok-b81", port=0) as hub:
        url = f"ws://127.0.0.1:{hub.port}/"
        rx = _link(url, "rx", on_payload=lambda _s, p: got.append(len(p)))
        try:
            _send_clips(url, rx, count=20, size=100_000)
            assert _wait(lambda: len(got) == 20)
            assert len(rx._inbox) == 0  # was 20 frames, 2 MB, before the fix
            assert rx.recv() == []
        finally:
            rx.close()


def test_link_without_callback_still_queues_for_recv() -> None:
    with HubServer(token="tok-b81", port=0) as hub:
        url = f"ws://127.0.0.1:{hub.port}/"
        rx = _link(url, "rx")
        try:
            _send_clips(url, rx, count=3, size=1000)
            frames: list[bytes] = []
            assert _wait(lambda: bool(frames.extend(rx.recv())) or len(frames) == 3)
            assert len(frames) == 3
        finally:
            rx.close()
