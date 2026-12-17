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

__all__ = [
    "CHUNK",
    "FORMATS",
    "MARKER_TARGET",
    "ORIGINAL_TARGET",
    "ConversionError",
    "ImageOffer",
    "convert",
    "marker_bytes",
    "offered_types",
    "parse_marker",
]


class ConversionError(Exception):
    """The image could not be converted to the asked type."""


def offered_types(native: str, fmt: str = "native") -> list[str]:
    """The image types listed for ``native`` in format mode ``fmt``, best first."""
    if fmt == "png":
        return ["image/png"]
    if fmt == "jpeg":
        return ["image/jpeg"]
    types = [native]
    if native != "image/png":
        types.append("image/png")
    return types


def marker_bytes(native: str, data: bytes) -> bytes:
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
    ) -> None:
        if fmt not in FORMATS:
            raise ValueError(f"unknown format {fmt!r}")
        self.data = data
        self.native = native
        self.fmt = fmt
        self._convert = converter
        self._cache: dict[str, bytes] = {}
        self.image_types = offered_types(native, fmt)

    def targets(self) -> list[str]:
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
    from Xlib import X, Xatom, display, error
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
    args = parser.parse_args(argv)
    data = sys.stdin.buffer.read()
    sys.stdin.close()
    if not data:
        print("clipsync-xowner: no image on stdin", file=sys.stderr)
        return 2
    os.chdir("/")  # do not keep the daemon's working directory busy
    return serve(ImageOffer(data, args.mime.lower(), args.format))


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
