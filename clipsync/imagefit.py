"""Shrink a copied image until it fits the transport (bug B17).

An image within the limit is never touched: same bytes, same content hash.  A bigger
one is re-encoded, in this order (the policy of the phone's ``clip/ImageFit.kt``):

1. PNG at full size (lossless; not tried for a JPEG source, it would only grow);
2. JPEG at full size, quality 90, 80, 70;
3. JPEG quality 80 at 3/4 of the previous size, until a side would drop below 64 px.

The wire format does not change: the result is an ordinary image payload.  Pillow is
imported only when an image is actually too big, so it is an optional dependency.
Nothing here logs image content: types, byte counts and pixel sizes only.
"""

from __future__ import annotations

import hashlib
import io
import logging
from dataclasses import dataclass
from typing import Any, Callable, Iterator

from .protocol import PayloadTooLarge

__all__ = [
    "LEGACY_IMAGE_BYTES",
    "MAX_SOURCE_IMAGE_BYTES",
    "MESH_IMAGE_BYTES",
    "mesh_frame_bytes",
    "mesh_state_payload_bytes",
    "Attempt",
    "ImageShrinker",
    "attempts",
]

logger = logging.getLogger("clipsync.imagefit")

# Raw image bytes sent as they are on the mesh; a bigger image is re-encoded.
# 2026-12-18 (images-and-ui): raised from 6_000_000 to 16_000_000 so photos keep
# their own format.  The mesh state value and the frame cap are raised to match
# (see mesh_state_payload_bytes / mesh_frame_bytes); meshcore's own defaults stay
# 8 MiB.  Undo: set this back to 6_000_000.
MESH_IMAGE_BYTES = 16_000_000
# The legacy single-relay path keeps the old 8 MiB frame budget.
LEGACY_IMAGE_BYTES = 8 * 1024 * 1024


def mesh_state_payload_bytes(image_bytes: int = MESH_IMAGE_BYTES) -> int:
    """State value cap that holds one clip frame with an image of ``image_bytes``.

    The clip frame is JSON with the image in base64 (4/3) plus a small header.
    """
    return 4 * ((image_bytes + 2) // 3) + 64 * 1024


def mesh_frame_bytes(image_bytes: int = MESH_IMAGE_BYTES) -> int:
    """Websocket frame cap for that state value after node encryption (Fernet, base64)."""
    state = mesh_state_payload_bytes(image_bytes)
    return 4 * ((state + 73 + 16 + 2) // 3) + 8192


# Bigger sources are refused without decoding them.
MAX_SOURCE_IMAGE_BYTES = 64 * 1024 * 1024
MAX_SOURCE_PIXELS = 100_000_000

JPEG_QUALITIES = (90, 80, 70)
SCALED_JPEG_QUALITY = 80
SCALE_STEP = 0.75
MIN_SIDE = 64
_MAX_SCALE_STEPS = 16


@dataclass(frozen=True)
class Attempt:
    mime: str
    quality: int
    width: int
    height: int


def attempts(source_mime: str, width: int, height: int) -> Iterator[Attempt]:
    """The encodings to try, best looking first."""
    if source_mime != "image/jpeg":
        yield Attempt("image/png", 100, width, height)
    for quality in JPEG_QUALITIES:
        yield Attempt("image/jpeg", quality, width, height)
    scale = 1.0
    for _ in range(_MAX_SCALE_STEPS):
        scale *= SCALE_STEP
        w, h = int(width * scale + 0.5), int(height * scale + 0.5)
        if min(w, h) < MIN_SIDE:
            return
        yield Attempt("image/jpeg", SCALED_JPEG_QUALITY, w, h)


class _PillowImage:
    """A decoded source that can be encoded as an :class:`Attempt`."""

    def __init__(self, data: bytes) -> None:
        from PIL import Image, ImageOps  # optional dependency

        self._resample = Image.Resampling.LANCZOS
        with Image.open(io.BytesIO(data)) as source:
            if source.width * source.height > MAX_SOURCE_PIXELS:
                raise ValueError(f"{source.width}x{source.height} is too many pixels")
            source.load()
            icc = source.info.get("icc_profile")
            source_mode = source.mode
            # Re-encoding drops EXIF, so apply the camera rotation to the pixels.
            # An animation keeps its first frame.
            image = ImageOps.exif_transpose(source)
        if image.mode.startswith("I"):  # 16-bit grey: convert() would clip it
            image = image.point(lambda value: value * (1 / 256)).convert("L")
        has_alpha = image.mode in ("RGBA", "LA", "PA") or "transparency" in image.info
        image = image.convert("RGBA" if has_alpha else "RGB")
        self._image = image
        self._has_alpha = has_alpha
        # A grey or CMYK profile does not describe the RGB pixels written here.
        self._icc = icc if source_mode in ("RGB", "RGBA", "P") else None
        self._flat: Any = None
        self.width, self.height = image.size

    def _flattened(self) -> Any:
        """RGB for JPEG: transparency goes on white."""
        if not self._has_alpha:
            return self._image
        if self._flat is None:
            from PIL import Image

            white = Image.new("RGBA", self._image.size, (255, 255, 255, 255))
            self._flat = Image.alpha_composite(white, self._image).convert("RGB")
        return self._flat

    def encode(self, attempt: Attempt) -> bytes:
        png = attempt.mime == "image/png"
        image = self._image if png else self._flattened()
        if (attempt.width, attempt.height) != image.size:
            image = image.resize((attempt.width, attempt.height), self._resample)
        out = io.BytesIO()
        options: dict[str, Any] = {"icc_profile": self._icc} if self._icc else {}
        if png:
            image.save(out, "PNG", **options)
        else:
            image.save(out, "JPEG", quality=attempt.quality, **options)
        return out.getvalue()


class ImageShrinker:
    """:meth:`fit` an image under ``limit`` bytes.

    The daemon reads the clipboard on every poll, so the result (or the failure) for
    the last source is kept.  The same source then gives the same bytes and the same
    content hash, which is also what stops it being sent again.
    """

    def __init__(self, limit: int, decode: Callable[[bytes], Any] = _PillowImage) -> None:
        if limit < 1:
            raise ValueError("limit must be >= 1")
        self.limit = limit
        self._decode = decode
        self._key: bytes | None = None
        self._result: tuple[bytes, str] | None = None
        self._error = ""

    def fit(self, data: bytes, mime: str) -> tuple[bytes, str]:
        """Return ``(bytes, mime)`` within the limit, or raise PayloadTooLarge."""
        if len(data) <= self.limit:
            return data, mime
        if len(data) > MAX_SOURCE_IMAGE_BYTES:
            raise PayloadTooLarge(f"image is {len(data)} bytes, too big to shrink")
        key = hashlib.sha256(mime.encode("ascii") + b"\0" + data).digest()
        if key != self._key:
            self._result, self._error = self._shrink(data, mime)
            self._key = key
        if self._result is None:
            raise PayloadTooLarge(self._error)
        return self._result

    def _shrink(self, data: bytes, mime: str) -> tuple[tuple[bytes, str] | None, str]:
        head = f"image is {len(data)} bytes, over {self.limit}"
        try:
            image = self._decode(data)
            for attempt in attempts(mime, image.width, image.height):
                out = image.encode(attempt)
                if 0 < len(out) <= self.limit:
                    logger.info(
                        "image shrunk to fit: %s %d bytes %dx%d -> %s %d bytes %dx%d",
                        mime, len(data), image.width, image.height,
                        attempt.mime, len(out), attempt.width, attempt.height,
                    )
                    return (out, attempt.mime), ""
        except ImportError:
            return None, f"{head}, and Pillow is not installed (apt install python3-pil)"
        except Exception as exc:  # any decoder failure: refuse this image, keep running
            return None, f"{head}, and could not be re-encoded ({type(exc).__name__})"
        return None, f"{head}, and no smaller encoding fits"
