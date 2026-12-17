"""B17: a laptop image too big for the mesh is shrunk, not dropped.

The policy and the wiring run everywhere, with a fake decoder.  The tests that encode
real pixels need Pillow and are skipped without it.
"""

from __future__ import annotations

import dataclasses
import io
import logging
import random

import pytest

from clipsync.clipboard import WlClipboardBackend, XclipClipboardBackend
from clipsync.config import DaemonConfig
from clipsync.daemon import build_clipboard
from clipsync.engine import SyncEngine
from clipsync.imagefit import (
    LEGACY_IMAGE_BYTES,
    MAX_SOURCE_IMAGE_BYTES,
    MESH_IMAGE_BYTES,
    mesh_frame_bytes,
    mesh_state_payload_bytes,
    Attempt,
    ImageShrinker,
    attempts,
)
from clipsync.protocol import (
    MAX_IMAGE_BYTES,
    ClipMessage,
    PayloadTooLarge,
    decode_frame,
    encode_frame,
    image_payload,
)
from clipsync.transport import make_pair
from meshcore.coordination import MAX_STATE_PAYLOAD_BYTES


class FakeImage:
    """Encodes to a size taken from a table, so the policy is tested without pixels."""

    def __init__(self, size_for, width: int = 4000, height: int = 3000) -> None:
        self.width, self.height = width, height
        self.size_for = size_for
        self.tried: list[Attempt] = []

    def encode(self, attempt: Attempt) -> bytes:
        self.tried.append(attempt)
        return b"j" * self.size_for(attempt)


def shrinker(limit: int, image: FakeImage) -> tuple[ImageShrinker, list[int]]:
    decoded: list[int] = []

    def decode(data: bytes) -> FakeImage:
        decoded.append(len(data))
        return image

    return ImageShrinker(limit, decode), decoded


def test_limit_leaves_room_for_the_clip_frame_in_a_mesh_state_value() -> None:
    message = ClipMessage(
        origin="d" * 128,
        seq=2**63,
        payload=image_payload(b"x" * MESH_IMAGE_BYTES, "image/jpeg"),
    )
    # 2026-12-18: the mesh cap is sized for MESH_IMAGE_BYTES (meshcore's default
    # stays 8 MiB, pinned by acceptance test S9).
    assert len(encode_frame(message)) <= mesh_state_payload_bytes()
    assert mesh_state_payload_bytes() > MAX_STATE_PAYLOAD_BYTES
    assert mesh_frame_bytes() > mesh_state_payload_bytes() * 4 // 3


def test_order_is_png_then_jpeg_quality_then_smaller_jpeg() -> None:
    plan = list(attempts("image/png", 400, 200))
    assert [(a.mime, a.quality, a.width, a.height) for a in plan[:6]] == [
        ("image/png", 100, 400, 200),
        ("image/jpeg", 90, 400, 200),
        ("image/jpeg", 80, 400, 200),
        ("image/jpeg", 70, 400, 200),
        ("image/jpeg", 80, 300, 150),
        ("image/jpeg", 80, 225, 113),
    ]
    assert min(plan[-1].width, plan[-1].height) >= 64
    assert next(iter(attempts("image/jpeg", 400, 200))).mime == "image/jpeg"


def test_image_within_the_limit_is_returned_unchanged_and_not_decoded() -> None:
    fit, decoded = shrinker(100, FakeImage(lambda a: 1))
    data = b"p" * 100
    out, mime = fit.fit(data, "image/png")
    assert out is data and mime == "image/png" and decoded == []


def test_first_attempt_that_fits_wins_and_the_log_has_sizes_only(caplog) -> None:
    image = FakeImage(lambda a: 50 if a.quality == 80 else 500)
    fit, _ = shrinker(100, image)
    caplog.set_level(logging.INFO, logger="clipsync.imagefit")
    logging.getLogger("clipsync.imagefit").addHandler(caplog.handler)
    try:
        out, mime = fit.fit(b"SECRETPIXELS" * 20, "image/png")
    finally:
        logging.getLogger("clipsync.imagefit").removeHandler(caplog.handler)
    assert (len(out), mime) == (50, "image/jpeg")
    assert [a.quality for a in image.tried] == [100, 90, 80]
    message = caplog.records[0].getMessage()
    assert message == (
        "image shrunk to fit: image/png 240 bytes 4000x3000 -> "
        "image/jpeg 50 bytes 4000x3000"
    )
    assert "SECRET" not in caplog.text


def test_the_same_source_is_encoded_once_and_gives_the_same_bytes() -> None:
    fit, decoded = shrinker(100, FakeImage(lambda a: 10))
    first = fit.fit(b"a" * 200, "image/png")
    assert fit.fit(b"a" * 200, "image/png") == first
    assert decoded == [200]
    fit.fit(b"b" * 200, "image/png")
    assert decoded == [200, 200]


def test_nothing_fits_is_refused_and_not_retried() -> None:
    fit, decoded = shrinker(100, FakeImage(lambda a: 101, width=200, height=200))
    for _ in range(3):
        with pytest.raises(PayloadTooLarge, match="no smaller encoding fits"):
            fit.fit(b"a" * 200, "image/png")
    assert decoded == [200]


def test_missing_pillow_and_undecodable_data_are_refused() -> None:
    def no_pillow(data: bytes):
        raise ImportError("No module named 'PIL'")

    def broken(data: bytes):
        raise ValueError("bad image")

    with pytest.raises(PayloadTooLarge, match="Pillow is not installed"):
        ImageShrinker(10, no_pillow).fit(b"a" * 20, "image/png")
    with pytest.raises(PayloadTooLarge, match=r"could not be re-encoded \(ValueError\)"):
        ImageShrinker(10, broken).fit(b"a" * 20, "image/png")


def test_a_huge_source_is_refused_without_decoding() -> None:
    fit, decoded = shrinker(100, FakeImage(lambda a: 10))
    with pytest.raises(PayloadTooLarge, match="too big to shrink"):
        fit.fit(bytes(MAX_SOURCE_IMAGE_BYTES + 1), "image/png")
    assert decoded == []


def test_build_clipboard_uses_the_mesh_limit_only_in_mesh_mode() -> None:
    mesh = DaemonConfig(
        device_id="lap",
        token="t",
        group_id="g",
        clipboard_backend="xclip",
        peers=({"device_id": "phone", "address": "127.0.0.1:9"},),
    )
    assert mesh.uses_meshcore()
    legacy = DaemonConfig(
        device_id="lap",
        token="t",
        relay_url="ws://127.0.0.1:1/",
        clipboard_backend="xclip",
    )
    assert not legacy.uses_meshcore()
    for config, limit in ((mesh, MESH_IMAGE_BYTES), (legacy, LEGACY_IMAGE_BYTES)):
        for backend, kind in (("xclip", XclipClipboardBackend), ("wayland", WlClipboardBackend)):
            built = build_clipboard(dataclasses.replace(config, clipboard_backend=backend))
            assert isinstance(built, kind)
            assert built._shrinker.limit == limit


# -- real pixels ----------------------------------------------------------------


class ImageRunner:
    """A clipboard holding one image, for either backend."""

    def __init__(self, data: bytes, mime: str) -> None:
        self.data, self.mime = data, mime

    def run(self, argv, stdin=None, timeout=None):
        assert stdin is None, "the source image must not be rewritten"
        if "TARGETS" in argv or "--list-types" in argv:
            return 0, self.mime.encode() + b"\n", b""
        return 0, self.data, b""


def noise_png(width: int, height: int, mode: str = "RGB") -> bytes:
    Image = pytest.importorskip("PIL.Image")
    bands = len(mode)
    pixels = random.Random(7).randbytes(width * height * bands)
    out = io.BytesIO()
    Image.frombytes(mode, (width, height), pixels).save(out, "PNG")
    return out.getvalue()


def opened(data: bytes):
    Image = pytest.importorskip("PIL.Image")
    image = Image.open(io.BytesIO(data))
    image.load()
    return image


@pytest.mark.parametrize("backend", [XclipClipboardBackend, WlClipboardBackend])
def test_oversize_png_is_sent_once_as_a_smaller_image(backend) -> None:
    source = noise_png(2400, 2400)  # noise does not compress: about 17.3 MB
    assert len(source) > MESH_IMAGE_BYTES
    clipboard = backend(ImageRunner(source, "image/png"), max_image_bytes=MESH_IMAGE_BYTES)
    ours, theirs = make_pair()
    ours.connect()
    theirs.connect()
    engine = SyncEngine("lap", clipboard, ours)
    assert engine.poll_once().sent == 1
    assert engine.poll_once().sent == 0  # same copy, same hash
    (frame,) = theirs.recv()
    payload = decode_frame(frame).payload
    assert payload.mime == "image/jpeg"
    assert len(payload.data) <= MESH_IMAGE_BYTES
    assert opened(payload.data).size == (2400, 2400)  # quality drops before size
    assert len(encode_frame(decode_frame(frame))) <= mesh_state_payload_bytes()


def test_image_over_the_protocol_limit_is_shrunk_too() -> None:
    source = noise_png(2400, 2400)  # about 17.3 MB, over the 16 MiB protocol limit
    assert len(source) > MAX_IMAGE_BYTES
    payload = XclipClipboardBackend(ImageRunner(source, "image/png")).read()
    assert payload is not None and len(payload.data) <= MAX_IMAGE_BYTES


def test_scales_down_when_quality_is_not_enough() -> None:
    source = noise_png(600, 400)
    out, mime = ImageShrinker(40_000).fit(source, "image/png")
    assert mime == "image/jpeg" and len(out) <= 40_000
    width, height = opened(out).size
    assert width < 600 and abs(width / height - 1.5) < 0.02


def test_transparency_goes_on_white_in_jpeg() -> None:
    Image = pytest.importorskip("PIL.Image")
    image = Image.new("RGBA", (800, 800), (0, 0, 0, 0))  # clear left half
    image.paste(Image.frombytes("RGBA", (400, 800), random.Random(3).randbytes(400 * 800 * 4)), (400, 0))
    out = io.BytesIO()
    image.save(out, "PNG")
    data, mime = ImageShrinker(len(out.getvalue()) // 2).fit(out.getvalue(), "image/png")
    assert mime == "image/jpeg"
    result = opened(data)
    red, green, blue = result.getpixel((result.width // 8, result.height // 2))
    assert min(red, green, blue) > 245


def test_camera_rotation_is_applied() -> None:
    Image = pytest.importorskip("PIL.Image")
    image = Image.frombytes("RGB", (600, 300), random.Random(5).randbytes(600 * 300 * 3))
    exif = Image.Exif()
    exif[274] = 6  # Orientation: rotate 90 degrees clockwise to display
    out = io.BytesIO()
    image.save(out, "JPEG", quality=100, exif=exif)
    data, _ = ImageShrinker(len(out.getvalue()) // 2).fit(out.getvalue(), "image/jpeg")
    width, height = opened(data).size
    assert height > width
