"""The headless ``file`` clipboard backend keeps images too (2026-12-31).

Separate daemon processes on a headless machine (``scripts/incoming_feed_live_check.py``) send
images through it. Text works exactly as before.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from clipsync.clipboard import ClipboardError, FileClipboardBackend
from clipsync.protocol import MAX_IMAGE_BYTES, image_payload, text_payload

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
JPEG = b"\xff\xd8\xff\xe0" + b"\x01" * 64
GIF = b"GIF89a" + b"\x02" * 64
WEBP = b"RIFF\x10\x00\x00\x00WEBPVP8 " + b"\x03" * 64


@pytest.mark.parametrize(
    ("raw", "mime"),
    [(PNG, "image/png"), (JPEG, "image/jpeg"), (GIF, "image/gif"), (WEBP, "image/webp")],
)
def test_an_image_file_reads_as_an_image(tmp_path: Path, raw: bytes, mime: str) -> None:
    path = tmp_path / "clip"
    path.write_bytes(raw)
    payload = FileClipboardBackend(path).read()
    assert payload is not None and payload.kind == "image"
    assert payload.mime == mime and payload.data == raw


def test_an_image_round_trips_through_write_and_read(tmp_path: Path) -> None:
    backend = FileClipboardBackend(tmp_path / "sub" / "clip")
    backend.write(image_payload(PNG, "image/png"))
    assert (tmp_path / "sub" / "clip").read_bytes() == PNG
    again = backend.read()
    assert again is not None and again.data == PNG and again.mime == "image/png"


def test_text_is_unchanged(tmp_path: Path) -> None:
    backend = FileClipboardBackend(tmp_path / "clip")
    backend.write(text_payload("hello, wörld"))
    payload = backend.read()
    assert payload is not None and payload.kind == "text" and payload.text == "hello, wörld"


def test_an_image_over_the_limit_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "clip"
    path.write_bytes(PNG + b"\x00" * MAX_IMAGE_BYTES)
    with pytest.raises(ClipboardError, match="over the image limit"):
        FileClipboardBackend(path).read()


def test_an_image_type_the_file_cannot_tell_apart_is_refused(tmp_path: Path) -> None:
    # An AVIF's bytes do not start with a magic this backend reads back, so it is refused
    # instead of being stored as something that later reads as text or garbage.
    with pytest.raises(ClipboardError, match="cannot keep"):
        FileClipboardBackend(tmp_path / "clip").write(image_payload(b"\x00\x00\x00\x1cftypavif", "image/avif"))


def test_binary_that_is_not_an_image_is_still_an_error(tmp_path: Path) -> None:
    path = tmp_path / "clip"
    path.write_bytes(b"\x89not-a-png")
    with pytest.raises(ClipboardError, match="not valid UTF-8"):
        FileClipboardBackend(path).read()
