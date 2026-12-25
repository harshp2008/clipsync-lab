"""Images-and-UI pass (2026-12-18): one clipboard item with several image types,
clipsync's own writes marked (echo guard), the 16 MB limit and the image notices.

Nothing here touches the real clipboard, X server or notification daemon.
"""

from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path

import pytest

from clipsync.clipboard import XclipClipboardBackend
from clipsync.config import DaemonConfig, load_config
from clipsync.engine import SyncEngine
from clipsync.imagefit import MESH_IMAGE_BYTES, mesh_frame_bytes, mesh_state_payload_bytes
from clipsync.notices import (
    ANNOUNCE_MIN_BYTES,
    Announce,
    DesktopNotifier,
    ImageNotices,
    announce_bytes,
    parse_announce,
)
from clipsync.protocol import (
    MAX_IMAGE_BYTES,
    SUPPORTED_IMAGE_MIMES,
    ClipMessage,
    encode_frame,
    image_payload,
    text_payload,
)
from clipsync.transport import make_pair
from clipsync.xowner import (
    MARKER_TARGET,
    ORIGINAL_TARGET,
    ConversionError,
    ImageOffer,
    convert,
    marker_bytes,
    offered_types,
    parse_marker,
)
from meshcore.config import MeshConfig, PeerConfig
from meshcore.coordination import MAX_STATE_PAYLOAD_BYTES

JPEG = b"\xff\xd8\xff\xe0" + b"j" * 2000


# -- the helper's offer ----------------------------------------------------------


def test_native_mode_offers_the_original_type_first_then_png() -> None:
    assert offered_types("image/jpeg") == ["image/jpeg", "image/png"]
    assert offered_types("image/png") == ["image/png"]
    assert offered_types("image/avif", "png") == ["image/png"]
    assert offered_types("image/webp", "jpeg") == ["image/jpeg"]


def test_offer_converts_lazily_once_and_serves_the_original_unchanged() -> None:
    calls = []

    def fake_convert(data, src, dst):
        calls.append((src, dst))
        return b"PNG:" + data[:4]

    offer = ImageOffer(JPEG, "image/jpeg", converter=fake_convert)
    assert offer.targets() == ["image/jpeg", "image/png", MARKER_TARGET]
    assert calls == []  # nothing converted until an app asks
    assert offer.get("image/jpeg") == JPEG
    assert offer.get("image/png") == b"PNG:" + JPEG[:4]
    assert offer.get("image/png") == b"PNG:" + JPEG[:4]
    assert calls == [("image/jpeg", "image/png")]
    assert offer.get("text/plain") is None
    assert offer.get(ORIGINAL_TARGET) is None  # the native type already is the original


def test_png_only_mode_keeps_the_original_behind_its_own_target() -> None:
    offer = ImageOffer(JPEG, "image/jpeg", "png", converter=lambda d, s, t: b"png")
    assert offer.targets() == ["image/png", MARKER_TARGET, ORIGINAL_TARGET]
    assert offer.get("image/jpeg") is None
    assert offer.get(ORIGINAL_TARGET) == JPEG


def test_a_failed_conversion_is_refused_not_fatal() -> None:
    def broken(data, src, dst):
        raise ConversionError("nope")

    offer = ImageOffer(JPEG, "image/jpeg", converter=broken)
    assert offer.get("image/png") is None
    assert offer.get("image/jpeg") == JPEG


def test_marker_round_trip_and_garbage() -> None:
    raw = marker_bytes("image/jpeg", JPEG)
    assert parse_marker(raw) == ("image/jpeg", hashlib.sha256(JPEG).hexdigest())
    assert json.loads(raw)["v"] == 1
    for bad in (b"", b"xx", b"[]", b'{"v":2}', b'{"v":1,"mime":"image/png","sha256":"ab"}'):
        assert parse_marker(bad) is None


def test_real_conversion_jpeg_to_png_and_png_to_jpeg() -> None:
    Image = pytest.importorskip("PIL.Image")
    out = io.BytesIO()
    Image.new("RGBA", (40, 30), (10, 200, 30, 128)).save(out, "PNG")
    png = out.getvalue()
    jpeg = convert(png, "image/png", "image/jpeg")
    assert jpeg[:2] == b"\xff\xd8"
    back = convert(jpeg, "image/jpeg", "image/png")
    assert back[:8] == b"\x89PNG\r\n\x1a\n"
    assert Image.open(io.BytesIO(back)).size == (40, 30)
    with pytest.raises(ConversionError):
        convert(b"not an image", "image/webp", "image/png")


# -- the backend: write through the helper, read its own item back ---------------


class OwnedClipboard:
    """xclip runner + helper launcher over one shared fake X selection."""

    def __init__(self) -> None:
        self.targets: dict[str, bytes] = {}
        self.launched: list[tuple[str, str]] = []
        self.reads: list[str] = []

    # image_owner(data, mime, fmt)
    def __call__(self, data: bytes, mime: str, fmt: str) -> None:
        offer = ImageOffer(data, mime, fmt, converter=lambda d, s, t: b"conv-" + t.encode())
        self.targets = {t: offer.get(t) for t in offer.targets()}
        self.launched.append((mime, fmt))

    def run(self, argv, stdin=None, timeout=None):
        if "-i" in argv:  # an xclip write (text)
            self.targets = {argv[-1]: stdin}
            return 0, b"", b""
        target = argv[-1]
        if target == "TARGETS":
            if not self.targets:
                return 1, b"", b"target TARGETS not available"
            return 0, "\n".join(["TARGETS", *self.targets]).encode(), b""
        self.reads.append(target)
        if target not in self.targets:
            return 1, b"", b"target not available"
        return 0, self.targets[target], b""


@pytest.mark.parametrize("fmt", ["native", "png", "jpeg"])
def test_the_own_item_reads_back_as_the_exact_payload_in_every_mode(fmt) -> None:
    clip = OwnedClipboard()
    backend = XclipClipboardBackend(clip, image_owner=clip, image_paste_format=fmt)
    payload = image_payload(JPEG, "image/jpeg")
    backend.write(payload)
    assert clip.launched == [("image/jpeg", fmt)]
    again = backend.read()
    assert again == payload
    assert again.content_hash() == payload.content_hash()
    # Fast path: only the small marker is read, never the image.
    assert clip.reads == [MARKER_TARGET]


@pytest.mark.parametrize("fmt", ["native", "png"])
def test_a_marked_item_from_an_earlier_write_is_read_exactly_not_converted(fmt) -> None:
    clip = OwnedClipboard()
    writer = XclipClipboardBackend(clip, image_owner=clip, image_paste_format=fmt)
    writer.write(image_payload(JPEG, "image/jpeg"))
    fresh = XclipClipboardBackend(clip, image_owner=clip)  # e.g. after a daemon restart
    payload = fresh.read()
    assert payload == image_payload(JPEG, "image/jpeg")
    assert "image/png" not in clip.reads


def test_a_forged_marker_is_ignored() -> None:
    clip = OwnedClipboard()
    clip.targets = {
        "image/png": b"\x89PNG-other",
        MARKER_TARGET: marker_bytes("image/png", b"something else"),
    }
    backend = XclipClipboardBackend(clip, image_owner=clip)
    payload = backend.read()
    assert payload is not None and payload.data == b"\x89PNG-other"


def test_text_still_goes_through_xclip_and_drops_the_own_image() -> None:
    clip = OwnedClipboard()
    backend = XclipClipboardBackend(clip, image_owner=clip)
    backend.write(image_payload(JPEG, "image/jpeg"))
    backend.write(text_payload("hello"))
    assert clip.targets == {"UTF8_STRING": b"hello"}
    assert backend.read() == text_payload("hello")


def test_helper_failure_falls_back_to_one_type_xclip() -> None:
    from clipsync.clipboard import ClipboardError

    clip = OwnedClipboard()

    def failing(data, mime, fmt):
        raise ClipboardError("no X")

    backend = XclipClipboardBackend(clip, image_owner=failing)
    backend.write(image_payload(JPEG, "image/jpeg"))
    assert clip.targets == {"image/jpeg": JPEG}


def test_an_injected_runner_alone_never_starts_the_real_helper() -> None:
    backend = XclipClipboardBackend(OwnedClipboard())
    assert backend._image_owner is None


def test_unknown_paste_format_is_refused() -> None:
    with pytest.raises(ValueError):
        XclipClipboardBackend(OwnedClipboard(), image_paste_format="avif")


# -- the must-pass echo test, laptop side ----------------------------------------


@pytest.mark.parametrize("fmt", ["native", "png", "jpeg"])
def test_a_received_image_is_never_sent_back(fmt) -> None:
    clip = OwnedClipboard()
    backend = XclipClipboardBackend(clip, image_owner=clip, image_paste_format=fmt)
    ours, theirs = make_pair()
    ours.connect()
    theirs.connect()
    engine = SyncEngine("laptop", backend, ours)
    msg = ClipMessage(origin="phone", seq=1, payload=image_payload(JPEG, "image/jpeg"))
    theirs.send(encode_frame(msg))
    stats = engine.poll_once()
    assert stats.applied == 1
    for _ in range(5):
        assert engine.poll_once().sent == 0
    assert theirs.recv() == []
    # A PNG or JPEG copy made for an app is not a new clip either.
    if fmt == "png":
        assert clip.targets["image/png"] != JPEG
    # The user copying something new still syncs.
    clip.targets = {"UTF8_STRING": b"new text"}
    assert engine.poll_once().sent == 1


# -- limits ----------------------------------------------------------------------


def test_limits_hold_a_16_mb_image_and_meshcore_defaults_stay_8_mib() -> None:
    assert MESH_IMAGE_BYTES == 16_000_000
    assert MAX_IMAGE_BYTES >= MESH_IMAGE_BYTES
    assert MAX_STATE_PAYLOAD_BYTES == 8 * 1024 * 1024
    peer = PeerConfig(device_id="p", name="p", address="127.0.0.1:9")
    mesh = DaemonConfig(device_id="lap", token="t", peers=(peer,))
    cfg = mesh.to_mesh_config()
    assert cfg.max_state_payload_bytes == mesh_state_payload_bytes()
    assert cfg.max_frame_bytes == mesh_frame_bytes()
    default = MeshConfig(device_id="a", name="a", token="t")
    assert default.max_state_payload_bytes == MAX_STATE_PAYLOAD_BYTES
    with pytest.raises(ValueError):
        MeshConfig(device_id="a", name="a", token="t", max_state_payload_bytes=0)


def test_new_image_types_are_supported() -> None:
    for mime in ("image/avif", "image/heic", "image/heif"):
        assert mime in SUPPORTED_IMAGE_MIMES
        assert image_payload(b"x" * 10, mime).mime == mime


# -- config ----------------------------------------------------------------------


def _write_config(tmp_path: Path, extra: str) -> Path:
    path = tmp_path / "c.toml"
    path.write_text('device_id = "lap"\ntoken = "t"\nrelay = {address = "127.0.0.1:1"}\n' + extra)
    return path


def test_config_image_options(tmp_path: Path) -> None:
    cfg = load_config(_write_config(tmp_path, ""))
    assert cfg.image_paste_format == "native" and cfg.notify_images is True
    cfg = load_config(_write_config(tmp_path, 'image_paste_format = "png"\nnotify_images = false\n'))
    assert cfg.image_paste_format == "png" and cfg.notify_images is False
    from clipsync.config import ConfigError

    with pytest.raises(ConfigError):
        load_config(_write_config(tmp_path, 'image_paste_format = "webp"\n'))
    with pytest.raises(ConfigError):
        load_config(_write_config(tmp_path, 'notify_images = "yes"\n'))


# -- announce + notices ----------------------------------------------------------


def test_announce_round_trip_and_rejects() -> None:
    raw = announce_bytes("a" * 64, "image/jpeg", 2_000_000, "Phone", ["laptop"])
    info = parse_announce(raw)
    assert info == Announce("a" * 64, "image/jpeg", 2_000_000, "Phone", ("laptop",))
    assert info.addressed_to("laptop") and not info.addressed_to("tablet")
    assert parse_announce(announce_bytes("a" * 64, "image/png", 1, "P", None)).to is None
    for bad in (b"", b"hello", b"{}", b'{"t":"incoming","v":1}', b"{" + b" " * 3000 + b"}"):
        assert parse_announce(bad) is None
    assert parse_announce(raw.replace(b"image/jpeg", b"text/plain")) is None


class FakeNotifier:
    def __init__(self) -> None:
        self.shown: list[tuple[int, str, str]] = []
        self.closed: list[int] = []
        self._next = 1

    def show(self, summary, body="", *, handle=None, expire_ms=-1):
        if handle is None:
            handle = self._next
            self._next += 1
        self.shown.append((handle, summary, body))
        return handle

    def close(self, handle):
        self.closed.append(handle)


class ManualTimers:
    def __init__(self) -> None:
        self.pending: list[list] = []

    def __call__(self, seconds, fn):
        entry = [seconds, fn, False]

        class Handle:
            def cancel(self_inner):
                entry[2] = True

        self.pending.append(entry)
        return Handle()

    def fire(self, index=0):
        seconds, fn, cancelled = self.pending.pop(index)
        if not cancelled:
            fn()


def _info(cid="c" * 64, size=3_000_000, to=None):
    return Announce(cid, "image/jpeg", size, "Phone", to)


def test_a_fast_image_shows_no_notice() -> None:
    notifier, timers = FakeNotifier(), ManualTimers()
    notices = ImageNotices(notifier, "laptop", timer=timers)
    notices.incoming(_info())
    notices.arrived("c" * 64)
    timers.fire()  # the 1 s timer was cancelled
    assert notifier.shown == []


def test_a_slow_image_shows_syncing_then_ready_then_closes() -> None:
    notifier, timers = FakeNotifier(), ManualTimers()
    notices = ImageNotices(notifier, "laptop", timer=timers)
    notices.incoming(_info())
    assert timers.pending[0][0] == 1.0
    timers.fire()
    assert notifier.shown == [(1, "Syncing image from Phone…", "3.0 MB JPEG")]
    notices.arrived("c" * 64)
    assert notifier.shown[-1] == (1, "Image from Phone is ready to paste", "3.0 MB JPEG")
    timers.pending = [t for t in timers.pending if not t[2]]
    timers.fire(len(timers.pending) - 1)
    assert notifier.closed == [1]


def test_an_image_that_never_lands_says_so() -> None:
    notifier, timers = FakeNotifier(), ManualTimers()
    notices = ImageNotices(notifier, "laptop", timer=timers)
    notices.incoming(_info())
    timers.fire()
    assert timers.pending[0][0] >= 30.0
    timers.fire()
    assert notifier.shown[-1][1] == "Image from Phone didn't arrive"
    notices.arrived("c" * 64)  # too late: nothing more
    assert len(notifier.shown) == 2


def test_an_image_for_another_device_is_ignored() -> None:
    notifier, timers = FakeNotifier(), ManualTimers()
    notices = ImageNotices(notifier, "laptop", timer=timers)
    notices.incoming(_info(to=("tablet",)))
    assert timers.pending == [] and notifier.shown == []


class AnnouncingPair:
    def __init__(self, inner) -> None:
        self.inner = inner
        self.announces: list[bytes] = []

    def announce(self, data):
        self.announces.append(data)

    def __getattr__(self, name):
        return getattr(self.inner, name)


def test_the_engine_announces_big_images_only_and_reports_arrival() -> None:
    ours, theirs = make_pair()
    ours.connect()
    theirs.connect()
    sender_clip = OwnedClipboard()
    sending = AnnouncingPair(ours)
    sender = SyncEngine("phone", XclipClipboardBackend(sender_clip, image_owner=sender_clip), sending,
                        display_name="Phone")
    big = b"\xff\xd8" + bytes(ANNOUNCE_MIN_BYTES)
    sender_clip.targets = {"image/jpeg": big}
    assert sender.poll_once().sent == 1
    (raw,) = sending.announces
    info = parse_announce(raw)
    assert info.name == "Phone" and info.size == len(big) and info.mime == "image/jpeg"

    sender_clip.targets = {"image/jpeg": b"\xff\xd8small"}
    assert sender.poll_once().sent == 1
    assert len(sending.announces) == 1  # small images are not announced
    sender_clip.targets = {"UTF8_STRING": b"text"}
    assert sender.poll_once().sent == 1
    assert len(sending.announces) == 1  # text never is

    notifier, timers = FakeNotifier(), ManualTimers()
    notices = ImageNotices(notifier, "laptop", timer=timers)
    notices.incoming(info)
    clip = OwnedClipboard()
    receiver = SyncEngine("laptop", XclipClipboardBackend(clip, image_owner=clip), theirs,
                          notices=notices)
    assert receiver.poll_once().applied == 3
    timers.fire()
    assert notifier.shown == []  # it landed before the notice was due


def test_a_too_large_local_copy_is_reported_once() -> None:
    from clipsync.protocol import PayloadTooLarge

    class Big:
        def read(self):
            raise PayloadTooLarge("image is too large")

        def write(self, payload):
            pass

    ours, _theirs = make_pair()
    ours.connect()
    notifier = FakeNotifier()
    notices = ImageNotices(notifier, "laptop", timer=ManualTimers())
    engine = SyncEngine("laptop", Big(), ours, notices=notices)
    for _ in range(4):
        engine.poll_once()
    assert [s[1] for s in notifier.shown] == ["Copied item not synced"]


def test_desktop_notifier_builds_gdbus_calls_and_replaces_by_id() -> None:
    calls: list[list[str]] = []

    def runner(argv):
        calls.append(argv)
        return "(uint32 42,)\n"

    notifier = DesktopNotifier(runner)
    handle = notifier.show("Syncing image from Phone…", "3.0 MB JPEG")
    notifier.show("It's ready", "", handle=handle, expire_ms=2000)
    notifier.close(handle)
    notifier.flush()
    assert calls[0][:3] == ["gdbus", "call", "--session"]
    assert calls[0][-6:-3] == ["'image-x-generic'", "'Syncing image from Phone…'", "'3.0 MB JPEG'"]
    assert calls[0][10] == "0"  # replaces_id: new notice
    assert calls[1][10] == "42"  # same notice, replaced in place
    assert "'transient': <true>" in calls[0][-2]
    assert calls[2][-1] == "42" and calls[2][-2].endswith("CloseNotification")
    notifier.show("it's", "a 'quote'")
    notifier.flush()
    assert calls[3][-5] == "'it\\'s'"
