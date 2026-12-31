"""Clipboard backend abstraction.

Four implementations:

* :class:`FakeClipboard` -- in-memory, used by every test in this repo.
* :class:`WlClipboardBackend` -- real Wayland (wl-clipboard) backend, the default.
* :class:`XclipClipboardBackend` -- X11/XWayland (xclip) backend, selected explicitly
  with ``clipboard_backend = "xclip"``.  On GNOME Wayland the compositor has no
  data-control protocol, so every ``wl-paste`` opens a transient window (taskbar
  flicker) and can hang; xclip goes through XWayland instead and does neither.
* :class:`FileClipboardBackend` -- headless/test-only text file backend, selected
  explicitly with ``clipboard_backend = "file"`` in the daemon config.  It is never
  selected by default and never touches the real clipboard.

``WlClipboardBackend`` and ``XclipClipboardBackend`` are **NOT executed in this run**.
Constructing them never spawns a process; ``read()``/``write()`` do, and are only
meant to be called by a human on a real desktop session.  Tests drive them with a
fake :class:`CommandRunner` and exercise the pure command builders.

Failure contract (see :data:`CLIPBOARD_FAILURES`): a backend converts any operating
system failure (timeout, missing binary, permission error, bad output) into
:class:`ClipboardError`, so the engine and the daemon poll loop never see a raw
``subprocess``/``OSError``.
"""

from __future__ import annotations

import hashlib
import importlib.util
import logging
import os
from pathlib import Path
import selectors
import shutil
import sys
import time
import signal
import subprocess
import tempfile
import threading
from dataclasses import dataclass, field
from typing import Callable, Iterable, Mapping, Protocol, runtime_checkable

from .config import ConfigError
from .imagefit import ImageShrinker
from .protocol import (
    MAX_IMAGE_BYTES,
    MAX_TEXT_BYTES,
    SUPPORTED_IMAGE_MIMES,
    SUPPORTED_TEXT_MIMES,
    ClipPayload,
    PayloadTooLarge,
    UnsupportedMime,
    image_payload,
    text_payload,
)
from .xowner import FORMATS as IMAGE_PASTE_FORMATS
from .xowner import MARKER_TARGET, ORIGINAL_TARGET, PNG_COPY_MAX_PIXELS, parse_marker

logger = logging.getLogger(__name__)

# Preferred order when several image types are offered by the source application.
_IMAGE_PREFERENCE = (
    "image/png",
    "image/webp",
    "image/jpeg",
    "image/gif",
    "image/avif",
    "image/heic",
    "image/heif",
)
_TEXT_PREFERENCE = ("text/plain", "text/html", "text/uri-list")


class ClipboardError(Exception):
    """A clipboard backend failed to read or write."""


# -- what is never synced -----------------------------------------------------
# A file manager offers these formats for "copy these files".  Nautilus also offers
# the file paths as plain text, so the marker alone decides (images still win).
_FILE_COPY_MARKER = "x-special/gnome-copied-files"


def _offered_set(types: Iterable[str]) -> set[str]:
    return {t.strip().lower() for t in types if t and t.strip()}


def is_file_manager_copy(types: Iterable[str]) -> bool:
    """True for a file copy in a file manager (and no image offered)."""
    offered = _offered_set(types)
    return _FILE_COPY_MARKER in offered and not offered & set(SUPPORTED_IMAGE_MIMES)


def is_local_file_list(raw: bytes) -> bool:
    """True if a ``text/uri-list`` names local files only."""
    lines = [line.strip() for line in raw.split(b"\n")]
    uris = [line for line in lines if line and not line.startswith(b"#")]
    return bool(uris) and all(uri[:5].lower() == b"file:" for uri in uris)


# Every failure a clipboard backend can hit on the operating-system side.  The
# engine catches this tuple around its read/write calls and the daemon poll loop
# catches it around a whole poll, so none of these can ever kill the daemon.
CLIPBOARD_FAILURES: tuple[type[BaseException], ...] = (
    ClipboardError,
    subprocess.TimeoutExpired,
    OSError,  # includes FileNotFoundError (missing binary), PermissionError, ...
)


@runtime_checkable
class ClipboardBackend(Protocol):
    def read(self) -> ClipPayload | None: ...

    def write(self, payload: ClipPayload) -> None: ...


@dataclass
class FakeClipboard:
    """In-memory clipboard for tests.  Never touches the real system clipboard."""

    payload: ClipPayload | None = None
    writes: list[ClipPayload] = field(default_factory=list)
    reads: int = 0
    fail_read: bool = False
    fail_write: bool = False
    def read(self) -> ClipPayload | None:
        self.reads += 1
        if self.fail_read:
            raise ClipboardError("injected read failure")
        return self.payload

    def write(self, payload: ClipPayload) -> None:
        if self.fail_write:
            raise ClipboardError("injected write failure")
        self.writes.append(payload)
        self.payload = payload

    def set_payload(self, payload: ClipPayload | None) -> None:
        """Simulate the user copying something (does not count as an engine write)."""
        self.payload = payload

    def clear(self) -> None:
        self.payload = None


def _file_image_mime(raw: bytes) -> str | None:
    """The image type of ``raw`` from its first bytes (the ``file`` backend), or None."""
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if raw.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if raw.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return "image/webp"
    return None


@dataclass
class FileClipboardBackend:
    """Clipboard backed by a plain file.  Test/headless use only.

    Not the default: select it with ``clipboard_backend = "file"`` plus
    ``clipboard_file = "/path/to/clip.txt"``.  Every ``read()`` re-reads the file,
    so the daemon's normal poll loop is the polling mechanism.  The file holds UTF-8
    text, or the raw bytes of a PNG, JPEG, GIF or WebP image (told apart by the
    image's first bytes, which are never valid UTF-8 text), so separate daemon
    processes can send images too (2026-12-31, the incoming-feed live check).

    This is a production seam for running real daemon processes on a headless
    machine (the deployment smoke test).  It never touches Wayland, ``wl-paste``
    or ``wl-copy``, and must not be used as the user's real clipboard.
    """

    path: str | Path

    def __post_init__(self) -> None:
        self.path = Path(self.path)

    def read(self) -> ClipPayload | None:
        try:
            raw = self.path.read_bytes()
        except FileNotFoundError:
            return None
        except OSError as exc:
            raise ClipboardError(f"cannot read clipboard file {self.path}: {exc}") from exc
        if not raw:
            return None
        image_mime = _file_image_mime(raw)
        if image_mime is not None:
            if len(raw) > MAX_IMAGE_BYTES:
                raise ClipboardError(
                    f"clipboard file {self.path} is {len(raw)} bytes, over the image limit"
                )
            return image_payload(raw, image_mime)
        if len(raw) > MAX_TEXT_BYTES:
            raise ClipboardError(
                f"clipboard file {self.path} is {len(raw)} bytes, over the text limit"
            )
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ClipboardError(
                f"clipboard file {self.path} is not valid UTF-8 text: {exc}"
            ) from exc
        return text_payload(text, "text/plain")

    def write(self, payload: ClipPayload) -> None:
        if payload.kind == "image" and payload.data is not None:
            if _file_image_mime(payload.data) is None:
                raise ClipboardError(
                    f"file clipboard backend cannot keep a {payload.mime} image"
                )
            raw = payload.data
        elif payload.kind == "text" and payload.text is not None:
            raw = payload.text.encode("utf-8")
            if len(raw) > MAX_TEXT_BYTES:
                raise ClipboardError(
                    f"text payload is {len(raw)} bytes, over the text limit"
                )
        else:
            raise ClipboardError("file clipboard backend supports text and image payloads only")
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(
                dir=str(self.path.parent), prefix=f".{self.path.name}.", suffix=".tmp"
            )
            try:
                with os.fdopen(fd, "wb") as handle:
                    handle.write(raw)
                os.replace(tmp_name, self.path)
            except BaseException:
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass
                raise
        except OSError as exc:
            raise ClipboardError(
                f"cannot write clipboard file {self.path}: {exc}"
            ) from exc


@runtime_checkable
class CommandRunner(Protocol):
    def run(
        self,
        argv: list[str],
        stdin: bytes | None = None,
        timeout: float | None = None,
    ) -> tuple[int, bytes, bytes]:
        """Run ``argv``, optionally feeding ``stdin``; return (rc, stdout, stderr).

        ``timeout`` is honoured by :class:`SubprocessRunner`; simplified fake runners
        may accept and ignore it (the backends pass it only for xclip).
        """


def _kill_process_group(proc: subprocess.Popen) -> None:
    """SIGKILL a ``start_new_session=True`` child's whole process group."""
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        try:
            proc.kill()
        except OSError:
            pass
    try:
        proc.wait(timeout=1.0)
    except (subprocess.TimeoutExpired, OSError):
        pass


def _feed_stdin(proc: subprocess.Popen, data: bytes) -> None:
    """Write ``data`` to ``proc``'s stdin and close it (runs in a helper thread)."""
    stdin = proc.stdin
    if stdin is None:  # pragma: no cover - Popen was created with stdin=PIPE
        return
    try:
        stdin.write(data)
    except (BrokenPipeError, OSError, ValueError):
        pass  # the child exited or closed stdin; the return code still tells the story
    finally:
        try:
            stdin.close()
        except (BrokenPipeError, OSError, ValueError):
            pass


class SubprocessRunner:
    """Default runner: real processes, hardened for fork-and-daemonize tools.

    * Reads (``stdin is None``) capture stdout/stderr; they are expected to exit.
    * Writes (``stdin`` given) send stdout/stderr to ``/dev/null`` on purpose.
      ``xclip -i``/``wl-copy`` fork a background child that keeps owning the
      selection and inherits its parent's file descriptors; piping stdout/stderr
      would make the parent's ``communicate()`` wait for that child forever.  With
      ``/dev/null`` only the direct parent is waited for and reaped.
    * Every child runs in a new session/process group so a timeout can kill the
      whole group, and the parent is always reaped: no zombies, no hangs.
    """

    def __init__(self, timeout: float = 10.0) -> None:
        self.timeout = float(timeout)

    def run(
        self,
        argv: list[str],
        stdin: bytes | None = None,
        timeout: float | None = None,
    ) -> tuple[int, bytes, bytes]:
        effective = self.timeout if timeout is None else float(timeout)
        if stdin is None:
            return self._run_capture(argv, effective)
        return self._run_feed(argv, stdin, effective)

    def _run_capture(self, argv: list[str], timeout: float) -> tuple[int, bytes, bytes]:
        proc = subprocess.Popen(
            argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        )
        try:
            out, err = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            _kill_process_group(proc)
            raise
        return proc.returncode, out or b"", err or b""

    def _run_feed(self, argv: list[str], stdin: bytes, timeout: float) -> tuple[int, bytes, bytes]:
        proc = subprocess.Popen(
            argv,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        writer = threading.Thread(target=_feed_stdin, args=(proc, stdin), daemon=True)
        writer.start()
        try:
            rc = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            _kill_process_group(proc)
            raise
        writer.join(timeout=1.0)
        return rc, b"", b""


def _run_command(
    runner: CommandRunner,
    argv: list[str],
    stdin: bytes | None = None,
    timeout: float | None = None,
) -> tuple[int, bytes, bytes]:
    """Call a runner, converting every OS-level failure into :class:`ClipboardError`."""
    try:
        if timeout is None:
            return runner.run(argv, stdin)
        return runner.run(argv, stdin, timeout=timeout)
    except ClipboardError:
        raise
    except subprocess.TimeoutExpired as exc:
        limit = exc.timeout
        detail = f"{limit:g} s" if isinstance(limit, (int, float)) else "the limit"
        raise ClipboardError(f"{argv[0]} timed out after {detail}") from exc
    except FileNotFoundError as exc:
        raise ClipboardError(f"{argv[0]} is not installed: {exc}") from exc
    except OSError as exc:
        raise ClipboardError(f"cannot run {argv[0]}: {exc}") from exc


def choose_mime(types: Iterable[str]) -> str | None:
    """Pick the best supported MIME type from a ``wl-paste --list-types`` listing.

    Images win over text: copying a screenshot or an image usually also advertises
    ``text/html``/``text/uri-list`` fallbacks, and the image is what the user meant.
    """
    offered = {t.strip().lower() for t in types if t and t.strip()}
    for mime in _IMAGE_PREFERENCE:
        if mime in offered:
            return mime
    for mime in SUPPORTED_IMAGE_MIMES:
        if mime in offered:
            return mime
    for mime in _TEXT_PREFERENCE:
        if mime in offered:
            return mime
    for mime in sorted(SUPPORTED_TEXT_MIMES):
        if mime in offered:
            return mime
    return None


class WlClipboardBackend:
    """Wayland clipboard backend based on ``wl-paste``/``wl-copy``.

    NOT EXECUTED IN THIS RUN.  Requires ``wl-clipboard`` on PATH and a live Wayland
    session.  ``runner`` is injectable so a future test could drive it with canned
    output without spawning processes.

    Known GNOME caveat: the core Wayland data device only delivers selection data to a
    focused client, so background reads can fail, hang or return stale offers; this is
    why the prototype ships a fake backend and a pluggable transport.
    """

    def __init__(
        self,
        runner: CommandRunner | None = None,
        *,
        max_image_bytes: int = MAX_IMAGE_BYTES,
    ) -> None:
        self._runner = runner or SubprocessRunner()
        self._shrinker = ImageShrinker(max_image_bytes)

    # -- pure helpers (safe to call anywhere) ---------------------------------
    @staticmethod
    def build_list_types_command() -> list[str]:
        return ["wl-paste", "--list-types"]

    @staticmethod
    def build_read_command(mime: str) -> list[str]:
        return ["wl-paste", "--no-newline", "--type", mime]

    @staticmethod
    def build_write_command(mime: str) -> list[str]:
        return ["wl-copy", "--type", mime]

    # -- real operations ------------------------------------------------------
    def _run(self, argv: list[str], stdin: bytes | None = None) -> bytes:
        rc, out, err = _run_command(self._runner, argv, stdin)
        if rc != 0:
            raise ClipboardError(
                f"{argv[0]} exited {rc}: {err.decode('utf-8', 'replace').strip()[:200]}"
            )
        return out

    def _list_types(self) -> list[str]:
        argv = self.build_list_types_command()
        rc, out, err = _run_command(self._runner, argv)
        if rc != 0:
            if _looks_like_empty(err):
                return []  # nothing copied: an empty clipboard, not a failure
            raise ClipboardError(
                f"{argv[0]} exited {rc}: {err.decode('utf-8', 'replace').strip()[:200]}"
            )
        return out.decode("utf-8", "replace").splitlines()

    def read(self) -> ClipPayload | None:
        types = self._list_types()
        if is_file_manager_copy(types):
            return None
        mime = choose_mime(types)
        if mime is None:
            return None
        raw = self._run(self.build_read_command(mime))
        if not raw:
            return None
        if mime == "text/uri-list" and is_local_file_list(raw):
            return None  # files with no text or image: nothing to sync
        if mime.startswith("image/"):
            return image_payload(*self._shrinker.fit(raw, mime))
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ClipboardError(f"clipboard holds invalid UTF-8 text: {exc}") from exc
        if len(text.encode("utf-8")) > MAX_TEXT_BYTES:
            raise PayloadTooLarge("text payload is too large")
        return text_payload(text, mime)

    def write(self, payload: ClipPayload) -> None:
        argv = self.build_write_command(payload.mime)
        stdin = payload.text.encode("utf-8") if payload.kind == "text" else payload.data
        assert stdin is not None
        self._run(argv, stdin)


def wl_clipboard_available() -> bool:
    """True if ``wl-paste``/``wl-copy`` are installed (does not run them)."""
    return bool(shutil.which("wl-paste") and shutil.which("wl-copy"))


# -- X11 / XWayland backend (xclip) --------------------------------------------
#
# GNOME's Wayland compositor does not implement the wl-clipboard data-control
# protocol.  ``wl-paste`` then goes through the normal data device, which shows a
# transient window on every poll (taskbar flicker) and can block for seconds.
# XWayland's clipboard bridge does not have that problem, and xclip is a tiny
# client for it.  This backend is opt-in: ``clipboard_backend = "xclip"``.

_XCLIP_READ_TIMEOUT = 2.0
_XCLIP_WRITE_TIMEOUT = 3.0
# xclip 0.13 cannot hand out more than one X request's worth of data (just under
# 1 MiB here): above that every paste hangs and the clipboard is stuck until the
# xclip process dies (bug B19).
XCLIP_MAX_WRITE_BYTES = 1_000_000

# X selection targets -> the text MIME type clipsync puts on the wire.
_TEXT_TARGET_ALIASES: dict[str, str] = {
    "utf8_string": "text/plain",
    "string": "text/plain",
    "text": "text/plain",
    "text/plain;charset=utf-8": "text/plain",
}
# Preference order between the three common text targets.
_XCLIP_TEXT_TARGET_ORDER = ("utf8_string", "string", "text/plain;charset=utf-8")
# xclip's way of saying "there is no selection" / "the owner went away".
_XCLIP_EMPTY_MARKERS = ("target not available", "no selection", "nothing is copied")


def _looks_like_empty(stderr: bytes) -> bool:
    text = stderr.decode("utf-8", "replace").lower()
    return any(marker in text for marker in _XCLIP_EMPTY_MARKERS)


def choose_xclip_target(targets: Iterable[str]) -> str | None:
    """Pick the best target from ``xclip -o -t TARGETS`` output.

    Same priority as :func:`choose_mime`: images win (a pasted screenshot also
    advertises text fallbacks), then ``UTF8_STRING``/``STRING``/
    ``text/plain;charset=utf-8``, then the plain text MIME types.  X selection
    targets are case-sensitive atoms, so the spelling xclip reported is returned
    unchanged.
    """
    offered: dict[str, str] = {}
    for raw in targets:
        name = raw.strip()
        if not name:
            continue
        offered.setdefault(name.lower(), name)
    for mime in _IMAGE_PREFERENCE:
        if mime in offered:
            return offered[mime]
    for mime in SUPPORTED_IMAGE_MIMES:
        if mime in offered:
            return offered[mime]
    for target in _XCLIP_TEXT_TARGET_ORDER:
        if target in offered:
            return offered[target]
    for mime in _TEXT_PREFERENCE:
        if mime in offered:
            return offered[mime]
    for mime in sorted(SUPPORTED_TEXT_MIMES):
        if mime in offered:
            return offered[mime]
    return None


def _xclip_text_mime(target: str) -> str:
    name = target.strip()
    mime = _TEXT_TARGET_ALIASES.get(name.lower(), name)
    if mime not in SUPPORTED_TEXT_MIMES:
        raise ClipboardError(f"xclip target {target!r} is not a supported text MIME type")
    return mime


def _xclip_write_target(mime: str) -> str:
    name = mime.strip()
    lowered = name.lower()
    if lowered in SUPPORTED_IMAGE_MIMES:
        return lowered
    if lowered == "text/plain":
        # UTF8_STRING is what X11 clients (and the XWayland bridge) expect for
        # UTF-8 text; the plain STRING target would be Latin-1.
        return "UTF8_STRING"
    if lowered in SUPPORTED_TEXT_MIMES:
        return lowered
    raise ClipboardError(f"cannot write unsupported MIME type {mime!r} with xclip")



# -- one clipboard item, several image types (2026-12-18, images-and-ui) -------
# xclip serves one type per process.  For a synced image the daemon starts
# ``clipsync.xowner`` instead, which serves the original type plus a PNG copy (or
# only PNG / only JPEG) as ONE clipboard item, and marks it as clipsync's own write.
# Undo: ``image_helper = false`` in the daemon config (old one-type xclip path).
_REPO_ROOT = str(Path(__file__).resolve().parent.parent)
_OWNER_READY_TIMEOUT = 3.0


def xowner_available() -> bool:
    """True if the helper can run here (python-xlib importable, DISPLAY set)."""
    if not str(os.environ.get("DISPLAY") or "").strip():
        return False
    return importlib.util.find_spec("Xlib") is not None


class XOwnerLauncher:
    """Start ``python -m clipsync.xowner`` and wait until it owns the clipboard.

    The helper runs in its own session, like xclip, so the clipboard keeps working
    after a daemon restart.  It exits by itself when another program takes the
    clipboard; finished helpers are reaped on the next launch.
    """

    def __init__(
        self,
        timeout: float = _OWNER_READY_TIMEOUT,
        png_copy_max_pixels: int | None = PNG_COPY_MAX_PIXELS,
    ) -> None:
        self._timeout = timeout
        self._png_copy_max_pixels = png_copy_max_pixels
        self._helpers: list[subprocess.Popen] = []

    def __call__(self, data: bytes, mime: str, fmt: str) -> None:
        self._reap()
        env = dict(os.environ)
        env["PYTHONPATH"] = _REPO_ROOT + (
            os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else ""
        )
        argv = [sys.executable, "-m", "clipsync.xowner", "--mime", mime, "--format", fmt]
        if self._png_copy_max_pixels is not None:
            argv += ["--png-copy-max-pixels", str(int(self._png_copy_max_pixels))]
        try:
            proc = subprocess.Popen(
                argv,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                cwd="/",
                env=env,
                start_new_session=True,
            )
        except OSError as exc:
            raise ClipboardError(f"cannot start clipboard helper: {exc}") from exc
        try:
            assert proc.stdin is not None and proc.stdout is not None
            proc.stdin.write(data)
            proc.stdin.close()
            if not self._wait_ready(proc):
                raise ClipboardError("clipboard helper did not take the clipboard")
        except (OSError, ClipboardError) as exc:
            _kill_process_group(proc)
            try:
                proc.wait(timeout=1.0)
            except subprocess.TimeoutExpired:
                pass
            if isinstance(exc, ClipboardError):
                raise
            raise ClipboardError(f"clipboard helper failed: {exc}") from exc
        self._helpers.append(proc)

    def _wait_ready(self, proc: subprocess.Popen) -> bool:
        assert proc.stdout is not None
        deadline = time.monotonic() + self._timeout
        buf = b""
        with selectors.DefaultSelector() as sel:
            sel.register(proc.stdout, selectors.EVENT_READ)
            while b"\n" not in buf:
                left = deadline - time.monotonic()
                if left <= 0 or not sel.select(left):
                    return False
                chunk = os.read(proc.stdout.fileno(), 64)
                if not chunk:
                    return False
                buf += chunk
        proc.stdout.close()
        return buf.split(b"\n", 1)[0].strip() == b"ready"

    def _reap(self) -> None:
        alive = []
        for proc in self._helpers:
            if proc.poll() is None:
                alive.append(proc)
        self._helpers = alive


_DEFAULT_OWNER = object()


class XclipClipboardBackend:
    """X11/XWayland clipboard backend based on ``xclip``.

    On a Wayland session anything over :data:`XCLIP_MAX_WRITE_BYTES` is written with
    ``wl-copy`` instead (reading it back through xclip works).

    Selected with ``clipboard_backend = "xclip"`` on GNOME Wayland sessions where
    the compositor has no data-control protocol.  NOT EXECUTED IN THIS RUN: every
    test drives ``runner`` with canned output, so no real xclip call is made.

    Read/write timeouts are deliberately short (2 s / 3 s): a wedged X server must
    never stall a poll for longer than that.
    """

    READ_TIMEOUT = _XCLIP_READ_TIMEOUT
    WRITE_TIMEOUT = _XCLIP_WRITE_TIMEOUT

    def __init__(
        self,
        runner: CommandRunner | None = None,
        *,
        max_image_bytes: int = MAX_IMAGE_BYTES,
        env: Mapping[str, str] | None = None,
        which: Callable[[str], str | None] | None = None,
        image_owner: Callable[[bytes, str, str], None] | None | object = _DEFAULT_OWNER,
        image_paste_format: str = "native",
        image_helper: bool = True,
        png_copy_max_pixels: int | None = PNG_COPY_MAX_PIXELS,
    ) -> None:
        if image_paste_format not in IMAGE_PASTE_FORMATS:
            raise ValueError(f"unknown image_paste_format {image_paste_format!r}")
        # The multi-type helper is the default only with the real runner; a test
        # that injects a runner gets the plain xclip path unless it passes one.
        if image_owner is _DEFAULT_OWNER:
            image_owner = None
            if runner is None and image_helper:
                if xowner_available():
                    image_owner = XOwnerLauncher(png_copy_max_pixels=png_copy_max_pixels)
                else:
                    # Review S3: say so once, so a fresh install without python-xlib
                    # does not silently lose the PNG copy and the own-write marker.
                    logger.warning(
                        "Image clipboard helper unavailable (python-xlib missing or no "
                        "DISPLAY): synced images are offered in one type only"
                    )
        self._helper_failed_logged = False
        self._runner = runner or SubprocessRunner()
        self._shrinker = ImageShrinker(max_image_bytes)
        self._env = env
        self._which = which
        self._image_owner = image_owner
        self._image_paste_format = image_paste_format
        # (sha256, payload) of the last image this backend wrote through the helper.
        self._own_image: tuple[str, ClipPayload] | None = None

    # -- pure helpers (safe to call anywhere) ---------------------------------
    @staticmethod
    def build_list_targets_command() -> list[str]:
        return ["xclip", "-selection", "clipboard", "-o", "-t", "TARGETS"]

    @staticmethod
    def build_read_command(target: str) -> list[str]:
        return ["xclip", "-selection", "clipboard", "-o", "-t", target]

    @staticmethod
    def build_write_command(target: str) -> list[str]:
        return ["xclip", "-selection", "clipboard", "-i", "-t", target]

    @staticmethod
    def write_target_for(mime: str) -> str:
        return _xclip_write_target(mime)

    # -- real operations ------------------------------------------------------
    def _run(
        self, argv: list[str], stdin: bytes | None = None, timeout: float | None = None
    ) -> tuple[int, bytes, bytes]:
        return _run_command(self._runner, argv, stdin, timeout)

    def _list_targets(self) -> list[str] | None:
        rc, out, err = self._run(
            self.build_list_targets_command(), timeout=self.READ_TIMEOUT
        )
        if rc != 0 or _looks_like_empty(err):
            # No selection owner (or xclip cannot see one) is an empty clipboard,
            # not a failure: the daemon must keep polling.
            return None
        return out.decode("utf-8", "replace").splitlines()

    def _read_target(self, target: str) -> bytes | None:
        rc, raw, err = self._run(self.build_read_command(target), timeout=self.READ_TIMEOUT)
        if _looks_like_empty(err):
            return None
        if rc != 0:
            raise ClipboardError(
                f"xclip exited {rc}: {err.decode('utf-8', 'replace').strip()[:200]}"
            )
        return raw or None

    def _read_own(self, targets: list[str]) -> ClipPayload | None:
        """The exact payload clipsync wrote, if the clipboard holds its own item.

        A marked item is never shrunk or converted: its bytes are the original ones,
        so the engine's echo guard sees the hash it wrote and sends nothing back.
        """
        marker = self._read_target(MARKER_TARGET)
        parsed = parse_marker(marker) if marker else None
        if parsed is None:
            return None
        mime, sha = parsed
        if self._own_image is not None and self._own_image[0] == sha:
            return self._own_image[1]
        offered = {t.strip() for t in targets}
        source = mime if mime in offered else ORIGINAL_TARGET
        if source not in offered:
            return None
        data = self._read_target(source)
        if not data or hashlib.sha256(data).hexdigest() != sha:
            return None
        try:
            return image_payload(data, mime)
        except (PayloadTooLarge, UnsupportedMime, ValueError):
            return None

    def read(self) -> ClipPayload | None:
        targets = self._list_targets()
        if targets is None or is_file_manager_copy(targets):
            return None
        if MARKER_TARGET in {t.strip() for t in targets}:
            own = self._read_own(targets)
            if own is not None:
                return own
        target = choose_xclip_target(targets)
        if target is None:
            return None
        rc, raw, err = self._run(
            self.build_read_command(target), timeout=self.READ_TIMEOUT
        )
        if _looks_like_empty(err):
            return None
        if rc != 0:
            raise ClipboardError(
                f"xclip exited {rc}: {err.decode('utf-8', 'replace').strip()[:200]}"
            )
        if not raw:
            return None
        if target.lower() == "text/uri-list" and is_local_file_list(raw):
            return None  # files with no text or image: nothing to sync
        if target.lower().startswith("image/"):
            return image_payload(*self._shrinker.fit(raw, target.lower()))
        if len(raw) > MAX_TEXT_BYTES:
            raise PayloadTooLarge("text payload is too large")
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ClipboardError(f"clipboard holds invalid UTF-8 text: {exc}") from exc
        if len(text.encode("utf-8")) > MAX_TEXT_BYTES:
            raise PayloadTooLarge("text payload is too large")
        return text_payload(text, _xclip_text_mime(target))

    def write(self, payload: ClipPayload) -> None:
        target = _xclip_write_target(payload.mime)
        data = payload.text.encode("utf-8") if payload.kind == "text" else payload.data
        if data is None:  # pragma: no cover - ClipPayload validates this
            raise ClipboardError("payload has no data to write")
        self._own_image = None
        if payload.kind == "image" and self._image_owner is not None:
            try:
                self._image_owner(data, target, self._image_paste_format)
            except ClipboardError as exc:
                # Fall back to the one-type xclip / wl-copy path below; log the first
                # failure only (review S3), never the image itself.
                if not self._helper_failed_logged:
                    self._helper_failed_logged = True
                    logger.warning("Image clipboard helper failed, using xclip: %s", exc)
            else:
                self._own_image = (hashlib.sha256(data).hexdigest(), payload)
                return
        argv = self.build_write_command(target)
        if len(data) > XCLIP_MAX_WRITE_BYTES and self._on_wayland():
            lookup = shutil.which if self._which is None else self._which
            if lookup("wl-copy") is None:
                raise ClipboardError(
                    f"{len(data)} bytes is more than xclip can serve; "
                    "install wl-clipboard"
                )
            argv = WlClipboardBackend.build_write_command(payload.mime)
        elif len(data) > XCLIP_MAX_WRITE_BYTES:
            # B77: a plain X11 session has no wl-copy to hand it to, and xclip would leave
            # the clipboard stuck (B19). Refuse it plainly; the image helper serves it.
            raise ClipboardError(
                f"{len(data)} bytes is more than xclip can serve on X11; "
                "install python-xlib for the image helper (pip install python-xlib, "
                "or the 'images' extra) and keep image_helper on"
            )
        rc, _out, err = self._run(argv, data, timeout=self.WRITE_TIMEOUT)
        if rc != 0:
            detail = err.decode("utf-8", "replace").strip()[:200]
            raise ClipboardError(
                f"{argv[0]} exited {rc}" + (f": {detail}" if detail else "")
            )

    def _on_wayland(self) -> bool:
        environ = os.environ if self._env is None else self._env
        return bool(str(environ.get("WAYLAND_DISPLAY") or "").strip())


def xclip_unavailable_reason(
    *,
    env: Mapping[str, str] | None = None,
    which: Callable[[str], str | None] | None = None,
) -> str | None:
    """Why the xclip backend cannot run here, or ``None`` when it can.

    Empty clipboard data, a missing selection owner or a transient xclip failure are
    run-time conditions, not startup problems; only a missing binary or an unset
    ``DISPLAY`` prevents the backend from working at all.
    """
    lookup = shutil.which if which is None else which
    environ = os.environ if env is None else env
    if lookup("xclip") is None:
        return (
            "the xclip backend needs the 'xclip' program on PATH, but xclip was not found"
        )
    if not str(environ.get("DISPLAY") or "").strip():
        return (
            "the xclip backend needs DISPLAY to be set (XWayland on a Wayland "
            "session), but DISPLAY is not set"
        )
    return None


def resolve_clipboard_backend(
    *,
    env: Mapping[str, str] | None = None,
    which: Callable[[str], str | None] | None = None,
) -> tuple[str, str]:
    """Auto-resolve the clipboard backend for the current environment.

    Resolution table:
    1. If XDG_SESSION_TYPE == "wayland" and xclip is on PATH and DISPLAY is set -> "xclip", "wayland session"
    2. Else if xclip is on PATH, DISPLAY is set and nothing says Wayland -> "xclip", "x11 session" (B70)
    3. Else if wl-paste and wl-copy are on PATH -> "wayland", "wl-clipboard on PATH"
    4. Else if xclip is on PATH and DISPLAY is set -> "xclip", "x11 session"
    5. Else raises :class:`ConfigError` listing missing tools and fix instructions.
    """
    lookup = shutil.which if which is None else which
    environ = os.environ if env is None else env

    session_type = str(environ.get("XDG_SESSION_TYPE") or "").strip().lower()
    has_xclip = lookup("xclip") is not None
    has_display = bool(str(environ.get("DISPLAY") or "").strip())
    has_wl = lookup("wl-paste") is not None and lookup("wl-copy") is not None

    if session_type == "wayland" and has_xclip and has_display:
        return "xclip", "wayland session"
    # B70 (2026-12-24): an X11 desktop that also has wl-clipboard installed (the installer
    # puts both on every laptop) picked wl-clipboard, which cannot work without Wayland.
    wayland = session_type == "wayland" or bool(str(environ.get("WAYLAND_DISPLAY") or "").strip())
    if has_xclip and has_display and not wayland:
        return "xclip", "x11 session"
    if has_wl:
        return "wayland", "wl-clipboard on PATH"
    if has_xclip and has_display:
        return "xclip", "x11 session"

    missing = [prog for prog in ("xclip", "wl-paste", "wl-copy") if lookup(prog) is None]
    details: list[str] = []
    if missing:
        details.append(f"missing tools on PATH: {', '.join(missing)}")
    if not has_display:
        details.append("DISPLAY is not set")
    detail_str = "; ".join(details) if details else "no supported backend available"
    raise ConfigError(
        f"no usable clipboard backend found ({detail_str}); install xclip or wl-clipboard"
    )


def backend_unavailable_reason(
    backend: str,
    *,
    env: Mapping[str, str] | None = None,
    which: Callable[[str], str | None] | None = None,
) -> str | None:
    """Startup check for the configured backend: a reason string or ``None``.

    The daemon turns a non-``None`` answer into a config error (exit code 2) instead
    of entering a poll loop that fails on every iteration.
    """
    name = (backend or "wayland").strip().lower()
    if name == "auto":
        try:
            resolve_clipboard_backend(env=env, which=which)
            return None
        except ConfigError as exc:
            return str(exc)
    if name == "xclip":
        return xclip_unavailable_reason(env=env, which=which)
    if name in ("wayland", "wl"):
        lookup = shutil.which if which is None else which
        missing = [prog for prog in ("wl-paste", "wl-copy") if lookup(prog) is None]
        if missing:
            return (
                "the wl (Wayland) backend needs "
                + " and ".join(missing)
                + ' on PATH; install wl-clipboard or set clipboard_backend = "xclip"'
            )
    return None


def xclip_available() -> bool:
    """True if xclip is installed and ``DISPLAY`` is set (does not run xclip)."""
    return xclip_unavailable_reason() is None


__all__ = [
    "CLIPBOARD_FAILURES",
    "ClipboardBackend",
    "ClipboardError",
    "CommandRunner",
    "FakeClipboard",
    "FileClipboardBackend",
    "SubprocessRunner",
    "WlClipboardBackend",
    "XOwnerLauncher",
    "XclipClipboardBackend",
    "xowner_available",
    "backend_unavailable_reason",
    "choose_mime",
    "choose_xclip_target",
    "is_file_manager_copy",
    "is_local_file_list",
    "resolve_clipboard_backend",
    "wl_clipboard_available",
    "xclip_available",
    "xclip_unavailable_reason",
]
