"""B19: xclip 0.13 cannot serve about 1 MiB or more, so large writes use wl-copy.

Measured on the laptop (GNOME Wayland): an image of 1,048,000 bytes written by xclip
could be pasted, one of 1,049,000 bytes hung every reader.  Fake runner only here.
"""

from __future__ import annotations

import pytest

from clipsync.clipboard import (
    XCLIP_MAX_WRITE_BYTES,
    ClipboardError,
    XclipClipboardBackend,
)
from clipsync.protocol import MAX_TEXT_BYTES, image_payload, text_payload

WAYLAND = {"WAYLAND_DISPLAY": "wayland-0", "DISPLAY": ":0"}
X11 = {"DISPLAY": ":0"}


class Recorder:
    def __init__(self, rc: int = 0) -> None:
        self.rc = rc
        self.calls: list[tuple[list[str], int]] = []

    def run(self, argv, stdin=None, timeout=None):
        self.calls.append((list(argv), len(stdin)))
        return self.rc, b"", b""


def backend(runner: Recorder, env, installed: bool = True) -> XclipClipboardBackend:
    return XclipClipboardBackend(
        runner, env=env, which=lambda name: f"/usr/bin/{name}" if installed else None
    )


def image(size: int):
    return image_payload(b"\x89PNG" + bytes(size - 4), "image/png")


def test_limit_is_below_the_measured_failure_and_above_any_text() -> None:
    assert MAX_TEXT_BYTES <= XCLIP_MAX_WRITE_BYTES < 1_048_000


def test_large_image_on_wayland_is_written_with_wl_copy() -> None:
    runner = Recorder()
    backend(runner, WAYLAND).write(image(XCLIP_MAX_WRITE_BYTES + 1))
    assert runner.calls == [(["wl-copy", "--type", "image/png"], XCLIP_MAX_WRITE_BYTES + 1)]


@pytest.mark.parametrize(
    "env, size",
    [(WAYLAND, XCLIP_MAX_WRITE_BYTES), (X11, XCLIP_MAX_WRITE_BYTES)],
)
def test_small_writes_stay_on_xclip(env, size) -> None:
    runner = Recorder()
    backend(runner, env).write(image(size))
    assert runner.calls[0][0][0] == "xclip"


def test_b77_a_large_image_on_plain_x11_without_the_helper_is_refused_not_left_stuck() -> None:
    runner = Recorder()
    with pytest.raises(ClipboardError, match="python-xlib"):
        backend(runner, X11).write(image(XCLIP_MAX_WRITE_BYTES + 1))
    assert runner.calls == [], "xclip is never started for it"


def test_text_stays_on_xclip() -> None:
    runner = Recorder()
    backend(runner, WAYLAND).write(text_payload("a" * MAX_TEXT_BYTES))
    assert runner.calls[0][0][0] == "xclip"


def test_without_wl_copy_a_large_image_is_refused_not_left_stuck() -> None:
    runner = Recorder()
    with pytest.raises(ClipboardError, match="install wl-clipboard"):
        backend(runner, WAYLAND, installed=False).write(image(XCLIP_MAX_WRITE_BYTES + 1))
    assert runner.calls == []


def test_wl_copy_failure_is_reported_by_name() -> None:
    with pytest.raises(ClipboardError, match="wl-copy exited 1"):
        backend(Recorder(rc=1), WAYLAND).write(image(XCLIP_MAX_WRITE_BYTES + 1))
