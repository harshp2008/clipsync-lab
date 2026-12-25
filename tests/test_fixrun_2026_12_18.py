"""Fix run after the 2026-12-18 review: PNG copy size cap (M1), failure notices (S1),
no converter means no PNG listed (S2), helper switch and logging (S3, S6), and the hub
no longer compressing frames (D9).

Nothing here touches the real clipboard, X server or notification daemon.
"""

from __future__ import annotations

import asyncio
import io
import logging
from pathlib import Path

import pytest

from clipsync import xowner
from clipsync.clipboard import XclipClipboardBackend
from clipsync.config import ConfigError, load_config
from clipsync.notices import Announce, ImageNotices
from clipsync.xowner import ImageOffer, offered_types, png_copy_fits
from meshcore.hub import HubServer
from meshcore.link import ws_connect
from tests.test_images_and_ui import FakeNotifier, ManualTimers

JPEG = b"\xff\xd8\xff\xe0" + b"j" * 2000


def _jpeg(width: int, height: int) -> bytes:
    Image = pytest.importorskip("PIL.Image")
    out = io.BytesIO()
    Image.new("RGB", (width, height), (10, 20, 30)).save(out, "JPEG", quality=50)
    return out.getvalue()


def _fake_convert(data: bytes, src: str, dst: str) -> bytes:
    return b"conv-" + dst.encode()


# -- M1: the PNG copy only for images up to the cap --------------------------------


def test_png_copy_fits_by_pixels_first_then_by_bytes() -> None:
    assert png_copy_fits(50_000_000, 12_000_000, max_pixels=12_600_000)
    assert not png_copy_fits(1_000, 24_000_000, max_pixels=12_600_000)
    # No pixel size (AVIF, HEIC, unreadable header): the original's size decides.
    assert png_copy_fits(7_000_000, None, max_pixels=12_600_000, max_bytes=8_000_000)
    assert not png_copy_fits(9_000_000, None, max_pixels=12_600_000, max_bytes=8_000_000)
    # 0 switches the copy off.
    assert not png_copy_fits(10, 10, max_pixels=0)


def test_a_photo_over_the_cap_keeps_only_its_own_type() -> None:
    big = _jpeg(4100, 3100)  # 12.7 MP: just over the default 12.6 MP
    offer = ImageOffer(big, "image/jpeg", converter=_fake_convert)
    assert offer.image_types == ["image/jpeg"]
    assert offer.get("image/png") is None
    small = _jpeg(4080, 3060)  # the A55's default photo size
    offer = ImageOffer(small, "image/jpeg", converter=_fake_convert)
    assert offer.image_types == ["image/jpeg", "image/png"]


def test_the_cap_does_not_touch_the_always_png_or_jpeg_modes() -> None:
    big = _jpeg(4100, 3100)
    assert ImageOffer(big, "image/jpeg", "png", converter=_fake_convert).image_types == [
        "image/png"
    ]


def test_the_cap_can_be_raised_or_switched_off() -> None:
    big = _jpeg(4100, 3100)
    offer = ImageOffer(big, "image/jpeg", converter=_fake_convert, max_copy_pixels=None)
    assert offer.image_types == ["image/jpeg", "image/png"]
    offer = ImageOffer(JPEG, "image/jpeg", converter=_fake_convert, max_copy_pixels=0)
    assert offer.image_types == ["image/jpeg"]


# -- S2: nothing listed that can't be made -----------------------------------------


def test_without_a_converter_only_the_original_is_listed_in_every_mode() -> None:
    for fmt in ("native", "png", "jpeg"):
        assert offered_types("image/jpeg", fmt, can_convert=False) == ["image/jpeg"]
    offer = ImageOffer(JPEG, "image/jpeg", "png", can_convert=False)
    assert offer.image_types == ["image/jpeg"]
    assert xowner.MARKER_TARGET in offer.targets()
    assert xowner.ORIGINAL_TARGET not in offer.targets()


def test_converter_available_needs_pillow(monkeypatch) -> None:
    import importlib.util

    real = importlib.util.find_spec
    monkeypatch.setattr(
        importlib.util, "find_spec", lambda name, *a: None if name == "PIL" else real(name, *a)
    )
    assert not xowner.converter_available("image/jpeg")
    assert ImageOffer(JPEG, "image/jpeg").image_types == ["image/jpeg"]


# -- S3 / S6: helper switch and its log line ---------------------------------------


def test_image_helper_false_uses_the_one_type_path(monkeypatch) -> None:
    monkeypatch.setattr("clipsync.clipboard.xowner_available", lambda: True)
    backend = XclipClipboardBackend(image_helper=False)
    assert backend._image_owner is None


def test_a_missing_helper_is_logged_once(monkeypatch, caplog) -> None:
    monkeypatch.setattr("clipsync.clipboard.xowner_available", lambda: False)
    with caplog.at_level(logging.WARNING, logger="clipsync.clipboard"):
        backend = XclipClipboardBackend()
    assert backend._image_owner is None
    assert any("helper unavailable" in r.getMessage() for r in caplog.records)


def _write_config(tmp_path: Path, extra: str) -> Path:
    path = tmp_path / "member.toml"
    path.write_text(
        'device_id = "lap"\nrelay = {address = "127.0.0.1:8765"}\ntoken = "tok"\n' + extra,
        encoding="utf-8",
    )
    return path


def test_config_keys_for_the_helper_and_the_cap(tmp_path) -> None:
    cfg = load_config(_write_config(tmp_path, ""))
    assert cfg.image_helper is True and cfg.png_copy_max_megapixels == 12.6
    cfg = load_config(
        _write_config(tmp_path, "image_helper = false\npng_copy_max_megapixels = 0\n")
    )
    assert cfg.image_helper is False and cfg.png_copy_max_megapixels == 0.0
    for bad in ('image_helper = "no"\n', "png_copy_max_megapixels = -1\n",
                "png_copy_max_megapixels = true\n"):
        with pytest.raises(ConfigError):
            load_config(_write_config(tmp_path, bad))


# -- S1: a failure ends the wait ---------------------------------------------------


def _info(cid: str = "c" * 64) -> Announce:
    return Announce(cid, "image/jpeg", 3_000_000, "Phone", None)


def test_a_failed_image_replaces_its_syncing_notice_and_never_says_didnt_arrive() -> None:
    notifier, timers = FakeNotifier(), ManualTimers()
    notices = ImageNotices(notifier, "laptop", timer=timers)
    notices.incoming(_info())
    timers.fire()  # "Syncing image from Phone…" shows as handle 1
    notices.failed("A synced image couldn't be put on the clipboard", content_hash="c" * 64)
    assert notifier.shown[-1] == (1, "A synced image couldn't be put on the clipboard", "")
    for entry in timers.pending:
        assert entry[2], "the give-up timer must be cancelled"


def test_a_failure_without_a_hash_ends_every_wait() -> None:
    notifier, timers = FakeNotifier(), ManualTimers()
    notices = ImageNotices(notifier, "laptop", timer=timers)
    notices.incoming(_info("a" * 64))
    notices.incoming(_info("b" * 64))
    notices.failed("A copied item was too large to receive")
    assert all(entry[2] for entry in timers.pending)
    notices.arrived("a" * 64)  # nothing pending any more
    assert [s[1] for s in notifier.shown] == ["A copied item was too large to receive"]


def test_a_dropped_image_closes_its_notice_quietly() -> None:
    notifier, timers = FakeNotifier(), ManualTimers()
    notices = ImageNotices(notifier, "laptop", timer=timers)
    notices.incoming(_info())
    timers.fire()
    notices.dropped("c" * 64)
    assert notifier.closed == [1]
    assert len(notifier.shown) == 1
    assert all(entry[2] for entry in timers.pending)


class _Recorder:
    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def failed(self, summary, body="", content_hash=None):
        self.calls.append(("failed", summary, content_hash))

    def dropped(self, content_hash):
        self.calls.append(("dropped", content_hash))

    def arrived(self, content_hash):
        self.calls.append(("arrived", content_hash))


def test_the_engine_reports_a_write_failure_with_the_images_hash(tmp_path) -> None:
    from clipsync.clipboard import ClipboardError
    from clipsync.engine import SyncEngine
    from clipsync.protocol import image_payload
    from clipsync.transport import make_pair

    class BrokenClipboard:
        def read(self):
            return None

        def write(self, payload):
            raise ClipboardError("no display")

    a, b = make_pair()
    sender = SyncEngine("phone", _ReadOnce(image_payload(JPEG, "image/jpeg")), a)
    recorder = _Recorder()
    receiver = SyncEngine("laptop", BrokenClipboard(), b, notices=recorder)
    sender.poll_once()
    receiver.poll_once()
    assert recorder.calls and recorder.calls[0][0] == "failed"
    assert recorder.calls[0][2] is not None and len(recorder.calls[0][2]) == 64


class _ReadOnce:
    def __init__(self, payload) -> None:
        self._payload = payload

    def read(self):
        return self._payload

    def write(self, payload):  # pragma: no cover - the sender never receives here
        self._payload = payload


# -- D9: the hub no longer deflates frames -----------------------------------------


def _extensions(ws) -> str:
    response = getattr(ws, "response", None)
    headers = response.headers if response is not None else ws.response_headers
    return headers.get("Sec-WebSocket-Extensions") or ""


def test_the_hub_agrees_to_no_compression_even_when_a_client_offers_it() -> None:
    hub = HubServer(token="d9-token", port=0)
    hub.start()
    try:

        async def probe() -> str:
            # The client offers permessage-deflate (the websockets default, like OkHttp).
            ws = await ws_connect(f"ws://127.0.0.1:{hub.port}/", "d9-token", open_timeout=5)
            try:
                return _extensions(ws)
            finally:
                await ws.close()

        assert "permessage-deflate" not in asyncio.run(probe())
    finally:
        hub.stop()


# -- B61: no resend while the receivers are still downloading -----------------------


class _Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


def test_a_held_large_clip_is_not_resent_while_the_receivers_download() -> None:
    from meshcore.delivery import RETRANSMIT, DeliveryTracker
    from meshcore.coordination import StateVersion

    clock = _Clock()
    tracker = DeliveryTracker(clock=clock, retry_after=2.0, ttl=600.0)
    v1 = StateVersion(1000, 0, "lap")
    frame_bytes = 14_400_000  # an 8 MB image
    tracker.published(v1, frame_bytes, "frame")
    tracker.sent(v1)
    clock.now += 1.0
    tracker.held(v1, ["phone", "tablet"])  # the hub has it; two receivers still downloading
    clock.now += 17.0  # past the upload wait (2 s + 14.4 s) that used to trigger the resend
    assert tracker.tick() is None
    tracker.acked(v1, "tablet")
    clock.now += 41.0  # 59 s after the hub's answer; it waits 2 s + 14.4 MB at 250 KB/s = 59.6 s
    assert tracker.tick() is None
    clock.now += 2.0
    assert tracker.tick() == (RETRANSMIT, v1, "frame"), "a receiver that never confirms still gets a resend"


def test_a_held_small_clip_keeps_the_usual_resend() -> None:
    from meshcore.delivery import RETRANSMIT, DeliveryTracker
    from meshcore.coordination import StateVersion

    clock = _Clock()
    tracker = DeliveryTracker(clock=clock, retry_after=2.0, ttl=600.0)
    v1 = StateVersion(1000, 0, "lap")
    tracker.published(v1, 200, "frame")
    tracker.sent(v1)
    clock.now += 0.1
    tracker.held(v1, ["phone"])
    clock.now += 2.2  # 2 s from the hub's answer, as before
    assert tracker.tick() == (RETRANSMIT, v1, "frame")
