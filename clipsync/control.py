"""Control socket between a running daemon and ``clipsync ignore-next`` / ``send``.

A unix stream socket (mode 0600) in the user's runtime directory.  One request per
connection: the client sends the command name and a newline, the daemon answers
``<exit code> <message>``.  No clipboard content ever crosses the socket.

Stdlib only and light to import: a clipboard manager runs ``clipsync ignore-next``
before every paste, so the client must not pull in the daemon.
"""

from __future__ import annotations

import argparse
import logging
import os
import socket
import stat
import sys
import threading
from pathlib import Path
from typing import Callable, Mapping, Sequence

__all__ = [
    "COMMANDS",
    "EXIT_NOTHING_TO_SEND",
    "EXIT_NOT_RUNNING",
    "EXIT_OK",
    "EXIT_OTHER",
    "SOCKET_ENV",
    "ControlServer",
    "request",
    "run_cli",
    "socket_path",
]

logger = logging.getLogger("clipsync.control")

EXIT_OK = 0
EXIT_NOT_RUNNING = 2
EXIT_NOTHING_TO_SEND = 3  # clipboard empty or sensitive (``send`` only)
EXIT_OTHER = 4

COMMANDS = ("ignore-next", "send")
# Overrides the default path, for both the daemon and the commands.
SOCKET_ENV = "CLIPSYNC_CONTROL_SOCKET"

_MAX_LINE = 512
_CLIENT_TIMEOUT = 5.0
_REQUEST_TIMEOUT = 1.0
_ACCEPT_TICK = 0.1

Handler = Callable[[str], "tuple[int, str]"]


def socket_path(env: Mapping[str, str] | None = None) -> Path | None:
    """``$CLIPSYNC_CONTROL_SOCKET``, else ``$XDG_RUNTIME_DIR/clipsync/control.sock``.

    ``None`` when neither is set: there is then no private place for the socket.
    """
    environ = os.environ if env is None else env
    override = str(environ.get(SOCKET_ENV) or "").strip()
    if override:
        return Path(override)
    runtime = str(environ.get("XDG_RUNTIME_DIR") or "").strip()
    if runtime:
        return Path(runtime) / "clipsync" / "control.sock"
    return None


def _read_line(conn: socket.socket) -> str:
    data = b""
    while b"\n" not in data and len(data) < _MAX_LINE:
        chunk = conn.recv(_MAX_LINE - len(data))
        if not chunk:
            break
        data += chunk
    return data.split(b"\n", 1)[0].decode("utf-8", "replace").strip()


def _connect(path: Path, timeout: float) -> socket.socket:
    conn = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        conn.settimeout(timeout)
        conn.connect(str(path))
    except BaseException:
        conn.close()
        raise
    return conn


def request(
    command: str, path: Path | None = None, *, timeout: float = _CLIENT_TIMEOUT
) -> tuple[int, str]:
    """Send one command to the daemon; return ``(exit code, message)``."""
    path = socket_path() if path is None else path
    if path is None:
        return EXIT_NOT_RUNNING, "daemon not running (XDG_RUNTIME_DIR is not set)"
    try:
        with _connect(path, timeout) as conn:
            conn.sendall(command.encode("ascii") + b"\n")
            reply = _read_line(conn)
    except (FileNotFoundError, ConnectionRefusedError):
        return EXIT_NOT_RUNNING, "daemon not running"
    except TimeoutError:
        return EXIT_OTHER, "the daemon did not answer in time"
    except OSError as exc:
        return EXIT_OTHER, f"control socket error: {type(exc).__name__}"
    code, _, message = reply.partition(" ")
    if code not in ("0", "3", "4"):
        return EXIT_OTHER, "unexpected reply from the daemon"
    return int(code), message


class ControlServer:
    """Serve commands on a unix socket from a background thread.

    ``handler(command)`` is called on that thread (one thread per connection), so it
    must do its own locking.
    """

    def __init__(self, path: Path, handler: Handler) -> None:
        self.path = Path(path)
        self._handler = handler
        self._sock: socket.socket | None = None
        self._identity: tuple[int, int] | None = None
        self._thread: threading.Thread | None = None
        self._stopping = threading.Event()

    def start(self) -> None:
        """Bind and listen.  Raises ``OSError`` if the path cannot be used safely.

        A socket left behind by a dead daemon is replaced; a live one, or a file that
        is not a socket, is left alone.
        """
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self._remove_stale()
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            sock.bind(str(self.path))
            # Before listen(): nobody can connect while the mode is still the umask's.
            os.chmod(self.path, 0o600)
            sock.listen(8)
            sock.settimeout(_ACCEPT_TICK)
            info = os.lstat(self.path)
        except BaseException:
            sock.close()
            raise
        self._identity = (info.st_dev, info.st_ino)
        self._sock = sock
        self._stopping.clear()
        self._thread = threading.Thread(
            target=self._serve, name="clipsync-control", daemon=True
        )
        self._thread.start()

    def _remove_stale(self) -> None:
        try:
            info = os.lstat(self.path)
        except FileNotFoundError:
            return
        if not stat.S_ISSOCK(info.st_mode):
            raise FileExistsError(f"{self.path} exists and is not a socket")
        try:
            _connect(self.path, 1.0).close()
        except ConnectionRefusedError:
            self.path.unlink(missing_ok=True)
            return
        except FileNotFoundError:
            return
        raise FileExistsError(f"another daemon is already listening on {self.path}")

    def _serve(self) -> None:
        sock = self._sock
        assert sock is not None
        while not self._stopping.is_set():
            try:
                conn, _ = sock.accept()
            except TimeoutError:
                continue
            except OSError:
                break
            threading.Thread(
                target=self._handle, args=(conn,), name="clipsync-control-req", daemon=True
            ).start()

    def _handle(self, conn: socket.socket) -> None:
        with conn:
            try:
                conn.settimeout(_REQUEST_TIMEOUT)
                command = _read_line(conn)
                if command in COMMANDS:
                    try:
                        code, message = self._handler(command)
                    except Exception as exc:  # noqa: BLE001 - answer, never die
                        # The type only: an exception text could quote the clipboard.
                        logger.warning(
                            "control command %s failed: %s", command, type(exc).__name__
                        )
                        code, message = EXIT_OTHER, "internal error"
                else:
                    code, message = EXIT_OTHER, "unknown command"
                conn.sendall(f"{code} {message}\n".encode("utf-8"))
            except OSError:
                pass  # the client went away or sent nothing

    def close(self) -> None:
        """Stop serving and remove the socket if it is still ours.  Idempotent."""
        self._stopping.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
        if self._sock is not None:
            self._sock.close()
            self._sock = None
        if self._identity is not None:
            try:
                info = os.lstat(self.path)
                if (info.st_dev, info.st_ino) == self._identity:
                    self.path.unlink()
            except OSError:
                pass
            self._identity = None


_HELP = {
    "ignore-next": "Do not sync the next clipboard change (window 3 s by default). "
    "Call it before setting the clipboard for a paste.",
    "send": "Send the current clipboard now, bypassing all suppression.",
}


def run_cli(argv: Sequence[str]) -> int:
    """``clipsync ignore-next|send``; ``argv[0]`` is the command name."""
    command = argv[0]
    parser = argparse.ArgumentParser(
        prog=f"clipsync {command}",
        description=_HELP[command],
        epilog="Exit codes: 0 ok, 2 daemon not running, "
        "3 clipboard empty or sensitive (send only), 4 other error.",
    )
    parser.add_argument("--socket", help=f"control socket (default: ${SOCKET_ENV} or the runtime dir)")
    try:
        args = parser.parse_args(list(argv[1:]))
    except SystemExit as exc:
        # argparse would exit 2, which here means "daemon not running".
        return EXIT_OK if exc.code in (0, None) else EXIT_OTHER

    code, message = request(command, Path(args.socket) if args.socket else None)
    if code != EXIT_OK:
        sys.stderr.write(f"clipsync {command}: {message}\n")
    return code
