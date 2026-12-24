"""B66: a received clip whose clipboard write failed once was lost on that device.

The hub does not repeat it (the frame did arrive) and the sender resends it once at most,
which the receiving node drops as already known.
"""

from __future__ import annotations

from clipsync.clipboard import ClipboardError
from clipsync.engine import WRITE_RETRY_S, SyncEngine
from clipsync.protocol import ClipMessage, ClipPayload, encode_frame
from clipsync.rules import Rules


def text(value: str) -> ClipPayload:
    return ClipPayload(kind="text", mime="text/plain", text=value)


class Clipboard:
    def __init__(self) -> None:
        self.value: ClipPayload | None = None
        self.failing = False
        self.lies = False  # reports a failure although the write got through
        self.writes = 0

    def read(self) -> ClipPayload | None:
        return self.value

    def write(self, payload: ClipPayload) -> None:
        self.writes += 1
        if self.lies:
            self.value = payload
        if self.failing or self.lies:
            raise ClipboardError("xclip timed out after 2 s")
        self.value = payload


class Wire:
    connected = True

    def __init__(self) -> None:
        self.inbox: list[bytes] = []
        self.sent: list[bytes] = []
        self.acked: list[bytes] = []

    def send(self, frame: bytes) -> None:
        self.sent.append(frame)

    def recv(self) -> list[bytes]:
        frames, self.inbox = self.inbox, []
        return frames

    def ack(self, frame: bytes) -> None:
        self.acked.append(frame)


class Device:
    def __init__(self, **kwargs) -> None:
        self.now = 1000.0
        self.clipboard, self.wire = Clipboard(), Wire()
        self.clipboard.value = text("old")
        self.engine = SyncEngine(
            "laptop", self.clipboard, self.wire, monotonic=lambda: self.now, **kwargs
        )
        self.engine.poll_once()
        self.wire.sent.clear()

    def receive(self, value: str, seq: int) -> bytes:
        frame = encode_frame(ClipMessage(origin="phone", seq=seq, payload=text(value)))
        self.wire.inbox.append(frame)
        self.engine.poll_once()
        return frame

    def run(self, seconds: float) -> None:
        for _ in range(int(seconds * 5)):
            self.now += 0.2
            self.engine.poll_once()


def test_b66_a_failed_write_is_tried_again_and_then_confirmed() -> None:
    device = Device()
    device.clipboard.failing = True
    frame = device.receive("from the phone", 1)
    assert device.wire.acked == []
    device.run(2.0)
    device.clipboard.failing = False
    device.run(3.0)
    assert device.clipboard.value == text("from the phone")
    assert device.wire.acked == [frame]
    writes = device.clipboard.writes
    device.run(60.0)
    assert device.clipboard.writes == writes
    assert device.wire.sent == []  # nothing echoed


def test_b66_a_copy_made_meanwhile_wins() -> None:
    device = Device()
    device.clipboard.failing = True
    device.receive("from the phone", 1)
    device.clipboard.failing = False
    device.clipboard.value = text("copied here")
    device.run(40.0)
    assert device.clipboard.value == text("copied here")
    assert len(device.wire.sent) == 1 and device.wire.acked == []


def test_b66_a_newer_clip_replaces_the_one_waiting() -> None:
    device = Device()
    device.clipboard.failing = True
    device.receive("first", 1)
    device.clipboard.failing = False
    second = device.receive("second", 2)
    device.run(40.0)
    assert device.clipboard.value == text("second")
    assert device.wire.acked == [second]


def test_b66_it_gives_up_in_the_end() -> None:
    device = Device()
    device.clipboard.failing = True
    device.receive("never", 1)
    device.run(sum(WRITE_RETRY_S) + 60.0)
    assert device.clipboard.writes == 1 + len(WRITE_RETRY_S)
    assert device.wire.acked == [] and device.clipboard.value == text("old")


def test_b66_a_write_that_got_through_in_spite_of_the_error_is_confirmed() -> None:
    device = Device()
    device.clipboard.lies = True
    frame = device.receive("from the phone", 1)
    device.run(5.0)
    assert device.wire.acked == [frame]
    assert device.clipboard.writes == 1 and device.wire.sent == []


def test_b66_pausing_forgets_it() -> None:
    rules = Rules()
    device = Device(rules=rules)
    device.clipboard.failing = True
    device.receive("from the phone", 1)
    device.clipboard.failing = False
    rules.set_paused(True)
    device.run(5.0)
    rules.set_paused(False)
    device.run(40.0)
    assert device.clipboard.value == text("old")
