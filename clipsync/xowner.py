"""Own the X clipboard and offer one image in several formats (one clipboard item).

xclip can serve only one type per process, so a synced JPEG used to be offered as
``image/jpeg`` alone, and apps that read PNG only (Brave, Win11Clip, Firefox on
Linux) saw nothing to paste.  This helper takes the CLIPBOARD selection the way
xclip does, but lists several targets for the same image:

* the original type, byte for byte (``--format native``, the default), plus
  ``image/png`` made from it, only when an app asks for it;
* or only ``image/png`` / only ``image/jpeg`` (``--format png`` / ``jpeg``);
* always :data:`MARKER_TARGET` (a small JSON: original type and SHA-256), plus
  :data:`ORIGINAL_TARGET` (the original bytes) when the original type itself is
  not listed (``png`` / ``jpeg`` modes).  The daemon reads these to know that the
  clipboard holds its own write and to get the exact bytes it wrote, so a
  converted copy can never be sent back as a new clip (echo).

It is still one clipboard item: clipboard managers see one entry that answers in
several formats, as copying from a browser gives one item with HTML and text.

Usage (the daemon starts it; it is not meant to be run by hand)::

    python3 -m clipsync.xowner --mime image/jpeg [--format native|png|jpeg] < image

It prints ``ready`` once it owns the clipboard, then serves paste requests until
another program takes the clipboard, and exits.  Large answers use the X INCR
protocol.  Nothing here logs image content: types and byte counts only.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import sys
from typing import Callable

MARKER_TARGET = "application/x-clipsync-own"
ORIGINAL_TARGET = "application/x-clipsync-original"
FORMATS = ("native", "png", "jpeg")
# Chunk size for INCR transfers (and the largest answer sent in one go).  python-xlib
# has no BIG-REQUESTS, so one request is at most 65535 * 4 bytes: stay well under it.
CHUNK = 64 * 1024
# Formats Pillow decodes on this laptop; others go through GdkPixbuf (AVIF, HEIC).
_PIL_TYPES = {"image/png", "image/jpeg", "image/webp", "image/gif"}
# 2026-12-18 fix run (review M1, D8): the extra PNG copy is offered only for images up
# to this size.  Win11Clip reads PNG only and keeps every entry as base64 PNG in memory
# and in one JSON file: a 6000x4000 photo became a 58.5 MB PNG, and two such entries
# killed it at 863 MB (B59).  12.6 MP lets the A55's default 12.5 MP photos through;
# 24 and 50 MP photos keep only their original type.  When the pixel size can't be
# read, the original's byte size decides.  Undo: ``png_copy_max_megapixels`` in the
# daemon config (0 = never offer the copy), or set these back to ``None``.
PNG_COPY_MAX_PIXELS: int | None = 12_600_000
PNG_COPY_MAX_BYTES: int | None = 8_000_000

__all__ = [
    "CHUNK",
    "FORMATS",
    "MARKER_TARGET",
    "ORIGINAL_TARGET",
    "PNG_COPY_MAX_BYTES",
    "PNG_COPY_MAX_PIXELS",
    "ConversionError",
    "ImageOffer",
    "convert",
    "converter_available",
    "image_pixels",
    "marker_bytes",
    "offered_types",
    "parse_marker",
    "png_copy_fits",
]


class ConversionError(Exception):
    """The image could not be converted to the asked type."""


def converter_available(native: str) -> bool:
    """True if :func:`convert` can decode ``native`` here (review S2).

    Every conversion ends in Pillow; AVIF, HEIC and other types also need GdkPixbuf.
    Listing a type the helper can't make would leave apps that pick it first (Brave,
    GIMP, LibreOffice) with nothing, though they could have used the original.
    """
    import importlib.util

    if importlib.util.find_spec("PIL") is None:
        return False
    if native in _PIL_TYPES:
        return True
    try:
        import gi

        gi.require_version("GdkPixbuf", "2.0")
        from gi.repository import GdkPixbuf  # noqa: F401
    except Exception:  # noqa: BLE001 - missing or broken GObject bindings
        return False
    return True


def image_pixels(data: bytes, mime: str) -> int | None:
    """Width x height read from the header only, or ``None`` if it can't be read."""
    if mime not in _PIL_TYPES:
        return None
    try:
        from PIL import Image

        with Image.open(io.BytesIO(data)) as img:  # lazy: decodes no pixels
            width, height = img.size
    except Exception:  # noqa: BLE001 - no Pillow, or not a readable header
        return None
    return width * height


def png_copy_fits(
    size: int,
    pixels: int | None,
    max_pixels: int | None = PNG_COPY_MAX_PIXELS,
    max_bytes: int | None = PNG_COPY_MAX_BYTES,
) -> bool:
    """True if an image this big may get the extra PNG copy (review M1)."""
    if max_pixels is not None and max_pixels <= 0:
        return False  # the copy is switched off
    if pixels is not None:
        return max_pixels is None or pixels <= max_pixels
    return max_bytes is None or size <= max_bytes


def offered_types(
    native: str,
    fmt: str = "native",
    *,
    can_convert: bool = True,
    copy_fits: bool = True,
) -> list[str]:
    """The image types listed for ``native`` in format mode ``fmt``, best first.

    Without a working converter only the original type is listed, whatever the mode,
    so an app always gets something it can paste.
    """
    if not can_convert:
        return [native]
    if fmt == "png":
        return ["image/png"]
    if fmt == "jpeg":
        return ["image/jpeg"]
    types = [native]
    if native != "image/png" and copy_fits:
        types.append("image/png")
    return types


def marker_bytes(native: str, data: bytes) -> bytes:
    """The marker target's bytes (original MIME type and SHA-256) that tag our own clipboard write."""
    body = {"mime": native, "sha256": hashlib.sha256(data).hexdigest(), "v": 1}
    return json.dumps(body, sort_keys=True, separators=(",", ":")).encode("ascii")


def parse_marker(raw: bytes) -> tuple[str, str] | None:
    """``(mime, sha256)`` from a marker, or ``None`` if it is not one of ours."""
    try:
        body = json.loads(raw.decode("ascii"))
    except (UnicodeDecodeError, ValueError):
        return None
    if not isinstance(body, dict) or body.get("v") != 1:
        return None
    mime, sha = body.get("mime"), body.get("sha256")
    if not isinstance(mime, str) or not isinstance(sha, str) or len(sha) != 64:
        return None
    return mime, sha


def _decode(data: bytes, mime: str):  # -> PIL.Image.Image
    from PIL import Image  # optional dependency, only needed to convert

    if mime in _PIL_TYPES:
        try:
            img = Image.open(io.BytesIO(data))
            img.seek(0)  # first frame of an animation
            img.load()
            return img
        except Exception as exc:  # noqa: BLE001 - any decoder failure
            raise ConversionError(f"cannot decode {mime}: {type(exc).__name__}") from exc
    # AVIF, HEIC and others: GNOME's image library has loaders Pillow 10 lacks.
    try:
        import gi

        gi.require_version("GdkPixbuf", "2.0")
        from gi.repository import GdkPixbuf

        loader = GdkPixbuf.PixbufLoader()
        loader.write(data)
        loader.close()
        pixbuf = loader.get_pixbuf()
        ok, png = pixbuf.save_to_bufferv("png", [], [])
        if not ok:
            raise ConversionError(f"cannot convert {mime}")
        img = Image.open(io.BytesIO(png))
        img.load()
        return img
    except ConversionError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise ConversionError(f"cannot decode {mime}: {type(exc).__name__}") from exc


def convert(data: bytes, src: str, dst: str) -> bytes:
    """``data`` (of type ``src``) as ``dst`` (``image/png`` or ``image/jpeg``)."""
    if src == dst:
        return data
    if dst not in ("image/png", "image/jpeg"):
        raise ConversionError(f"cannot convert to {dst}")
    img = _decode(data, src)
    out = io.BytesIO()
    if dst == "image/png":
        if img.mode not in ("RGB", "RGBA", "L", "LA", "P", "I;16"):
            img = img.convert("RGBA")
        img.save(out, "PNG", compress_level=1)  # fast; size matters less than time
    else:
        from PIL import Image

        if img.mode in ("RGBA", "LA", "P"):
            rgba = img.convert("RGBA")
            flat = Image.new("RGB", rgba.size, (255, 255, 255))
            flat.paste(rgba, mask=rgba.split()[3])
            img = flat
        elif img.mode != "RGB":
            img = img.convert("RGB")
        img.save(out, "JPEG", quality=92)
    return out.getvalue()


class ImageOffer:
    """What the helper serves: target name -> bytes, converted on first request."""

    def __init__(
        self,
        data: bytes,
        native: str,
        fmt: str = "native",
        converter: Callable[[bytes, str, str], bytes] = convert,
        *,
        can_convert: bool | None = None,
        max_copy_pixels: int | None = PNG_COPY_MAX_PIXELS,
    ) -> None:
        if fmt not in FORMATS:
            raise ValueError(f"unknown format {fmt!r}")
        self.data = data
        self.native = native
        self.fmt = fmt
        self._convert = converter
        self._cache: dict[str, bytes] = {}
        if can_convert is None:
            # A converter passed in (tests) is taken to work; the real one is checked.
            can_convert = converter is not convert or converter_available(native)
        fits = png_copy_fits(len(data), image_pixels(data, native), max_copy_pixels)
        self.image_types = offered_types(
            native, fmt, can_convert=can_convert, copy_fits=fits
        )

    def targets(self) -> list[str]:
        """The X targets offered for this image, in order."""
        extra = [] if self.native in self.image_types else [ORIGINAL_TARGET]
        return [*self.image_types, MARKER_TARGET, *extra]

    def get(self, target: str) -> bytes | None:
        """The bytes for ``target``, or ``None`` if it is not offered or fails."""
        if target == MARKER_TARGET:
            return marker_bytes(self.native, self.data)
        if target == ORIGINAL_TARGET:
            return self.data if ORIGINAL_TARGET in self.targets() else None
        if target == self.native and target in self.image_types:
            return self.data
        if target not in self.image_types:
            return None
        if target not in self._cache:
            try:
                self._cache[target] = self._convert(self.data, self.native, target)
            except ConversionError as exc:
                print(f"clipsync-xowner: {exc}", file=sys.stderr)
                return None
        return self._cache[target]


# -- the X side (needs a display; not run by the test suite) ------------------
def serve(offer: ImageOffer) -> int:  # pragma: no cover - needs a real X server
    from Xlib import X, Xatom, display
    from Xlib.protocol import event

    d = display.Display()
    d.set_error_handler(lambda *args: None)  # a requestor that vanished is not fatal
    atom = d.intern_atom
    clipboard = atom("CLIPBOARD")
    targets_atom, timestamp_atom = atom("TARGETS"), atom("TIMESTAMP")
    incr_atom = atom("INCR")
    offered = {atom(name): name for name in offer.targets()}

    win = d.screen().root.create_window(
        0, 0, 1, 1, 0, X.CopyFromParent, event_mask=X.PropertyChangeMask
    )
    # A real server timestamp for the ownership (CurrentTime confuses some apps).
    win.change_property(atom("CLIPSYNC_TS"), Xatom.STRING, 8, b"")
    d.flush()
    owned_at = X.CurrentTime
    while True:
        ev = d.next_event()
        if ev.type == X.PropertyNotify and ev.window.id == win.id:
            owned_at = ev.time
            break
    win.set_selection_owner(clipboard, owned_at)
    d.flush()
    owner = d.get_selection_owner(clipboard)
    if owner == X.NONE or getattr(owner, "id", None) != win.id:
        print("clipsync-xowner: could not take the clipboard", file=sys.stderr)
        return 2
    sys.stdout.write("ready\n")
    sys.stdout.flush()
    sys.stdout.close()

    # (requestor window id, property atom) -> [requestor, type atom, data, offset]
    transfers: dict[tuple[int, int], list] = {}

    def answer(ev) -> None:
        prop = ev.property if ev.property != X.NONE else ev.target
        requestor = ev.requestor
        result_prop = prop
        try:
            if ev.target == targets_atom:
                atoms = [targets_atom, timestamp_atom, *offered.keys()]
                requestor.change_property(prop, Xatom.ATOM, 32, atoms)
            elif ev.target == timestamp_atom:
                requestor.change_property(prop, Xatom.INTEGER, 32, [owned_at])
            elif ev.target in offered:
                data = offer.get(offered[ev.target])
                if data is None:
                    result_prop = X.NONE
                elif len(data) <= CHUNK:
                    requestor.change_property(prop, ev.target, 8, data)
                else:
                    requestor.change_attributes(event_mask=X.PropertyChangeMask)
                    requestor.change_property(prop, incr_atom, 32, [len(data)])
                    transfers[(requestor.id, prop)] = [requestor, ev.target, data, 0]
            else:
                result_prop = X.NONE  # MULTIPLE and unknown targets are refused
        except Exception:  # noqa: BLE001 - one bad request must not end the helper
            result_prop = X.NONE
        notify = event.SelectionNotify(
            time=ev.time,
            requestor=requestor,
            selection=ev.selection,
            target=ev.target,
            property=result_prop,
        )
        try:
            requestor.send_event(notify)
            d.flush()
        except Exception:  # noqa: BLE001
            pass

    def more(ev) -> None:
        key = (ev.window.id, ev.atom)
        transfer = transfers.get(key)
        if transfer is None or ev.state != X.PropertyDelete:
            return
        requestor, type_atom, data, offset = transfer
        chunk = data[offset : offset + CHUNK]
        try:
            requestor.change_property(ev.atom, type_atom, 8, chunk)
        except Exception:  # noqa: BLE001
            transfers.pop(key, None)
            return
        d.flush()
        if not chunk:
            transfers.pop(key, None)  # the empty chunk ends the transfer
        else:
            transfer[3] = offset + len(chunk)

    while True:
        ev = d.next_event()
        if ev.type == X.SelectionRequest:
            answer(ev)
        elif ev.type == X.PropertyNotify:
            more(ev)
        elif ev.type == X.SelectionClear and ev.atom == clipboard:
            return 0


def main(argv: list[str] | None = None) -> int:  # pragma: no cover - entry point
    parser = argparse.ArgumentParser(prog="clipsync-xowner")
    parser.add_argument("--mime", required=True)
    parser.add_argument("--format", default="native", choices=FORMATS)
    parser.add_argument(
        "--png-copy-max-pixels", type=int, default=PNG_COPY_MAX_PIXELS,
        help="largest image (pixels) that gets the extra PNG copy; 0 = never",
    )
    args = parser.parse_args(argv)
    data = sys.stdin.buffer.read()
    sys.stdin.close()
    if not data:
        print("clipsync-xowner: no image on stdin", file=sys.stderr)
        return 2
    os.chdir("/")  # do not keep the daemon's working directory busy
    offer = ImageOffer(
        data, args.mime.lower(), args.format, max_copy_pixels=args.png_copy_max_pixels
    )
    return serve(offer)


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
