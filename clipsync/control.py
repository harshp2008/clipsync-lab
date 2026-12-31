"""Control socket between a running daemon and the ``clipsync`` commands.

A unix stream socket (mode 0600) in the user's runtime directory.  One request per
connection: the client sends one line (a command name, then its words) and a newline, the
daemon answers ``<exit code> <message>``.  No clipboard content ever crosses the socket.

Commands: ``ignore-next`` and ``send`` (as before), ``status`` (one JSON snapshot),
``rules get`` / ``rules set <send|receive> <device-id> <on|off>``, ``pause on|off|status``
and ``subscribe``, which does not end after one reply: the daemon streams one JSON object
per line (a ``snapshot`` first, then ``roster``, ``flow``, ``hub`` and ``rules`` events)
until the client closes the connection.  See docs/design/status-protocol.md.

Stdlib only and light to import: a clipboard manager runs ``clipsync ignore-next``
before every paste, so the client must not pull in the daemon.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import select
import socket
import stat
import struct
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
    "Subscription",
    "request",
    "run_cli",
    "socket_path",
]

logger = logging.getLogger("clipsync.control")

EXIT_OK = 0
EXIT_NOT_RUNNING = 2
EXIT_NOTHING_TO_SEND = 3  # clipboard empty (``send`` only)
EXIT_OTHER = 4

COMMANDS = ("ignore-next", "send", "status", "subscribe", "rules", "pause", "pair", "group")
# Commands whose reply is worth printing on success (the first two are silent).
_PRINTS_REPLY = ("status", "rules", "pause", "pair", "group")
# Overrides the default path, for both the daemon and the commands.
SOCKET_ENV = "CLIPSYNC_CONTROL_SOCKET"

_MAX_LINE = 512
_MAX_REPLY = 1 << 20  # a status snapshot is a few KB; this only bounds a broken peer
_MAX_SUBSCRIBERS = 16
_CLIENT_TIMEOUT = 5.0
_REQUEST_TIMEOUT = 1.0
_ACCEPT_TICK = 0.1

Handler = Callable[[str], "tuple[int, str]"]


class Subscription:
    """What :class:`ControlServer` needs from a ``subscribe`` source.

    ``initial`` is the first event (a snapshot); ``get(timeout)`` returns the next event
    or ``None``; ``close()`` ends it.  The daemon provides the real one.
    """

    initial: dict

    def get(self, timeout: float) -> dict | None:  # pragma: no cover - interface
        raise NotImplementedError

    def close(self) -> None:  # pragma: no cover - interface
        raise NotImplementedError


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


def peer_uid(conn: socket.socket) -> int | None:
    """The user id of the process at the other end (``SO_PEERCRED``), or ``None`` where
    the system cannot tell."""
    option = getattr(socket, "SO_PEERCRED", None)
    if option is None:
        return None
    try:
        creds = conn.getsockopt(socket.SOL_SOCKET, option, struct.calcsize("3i"))
    except OSError:
        return None
    _pid, uid, _gid = struct.unpack("3i", creds)
    return uid


def _read_line(conn: socket.socket, limit: int = _MAX_LINE) -> str:
    data = b""
    while b"\n" not in data and len(data) < limit:
        chunk = conn.recv(min(65536, limit - len(data)))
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
    """Send one command line to the daemon; return ``(exit code, message)``."""
    path = socket_path() if path is None else path
    if path is None:
        return EXIT_NOT_RUNNING, "daemon not running (XDG_RUNTIME_DIR is not set)"
    try:
        with _connect(path, timeout) as conn:
            conn.sendall(command.encode("utf-8") + b"\n")
            reply = _read_line(conn, _MAX_REPLY)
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

    ``handler(line)`` is called on that thread (one thread per connection) with the whole
    request line, so it must do its own locking.  ``subscribe()`` (optional) opens an event
    stream for the ``subscribe`` command.
    """

    def __init__(
        self,
        path: Path,
        handler: Handler,
        subscribe: Callable[[], Subscription] | None = None,
    ) -> None:
        self.path = Path(path)
        self._handler = handler
        self._subscribe = subscribe
        self._subscribers = 0
        self._subscribers_lock = threading.Lock()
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
            # The socket is 0600 in a 0700 directory already; this also refuses another
            # user that got a descriptor some other way (design incoming-status-feed 8).
            uid = peer_uid(conn)
            if uid is not None and uid != os.getuid():
                logger.warning("control socket: refused a connection from another user")
                return
            try:
                conn.settimeout(_REQUEST_TIMEOUT)
                line = _read_line(conn)
                command = line.split(" ", 1)[0]
                if command == "subscribe":
                    self._stream(conn, line)
                    return
                if command in COMMANDS:
                    try:
                        code, message = self._handler(line)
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

    def _stream(self, conn: socket.socket, line: str) -> None:
        """``subscribe``: write one JSON object per line until the client goes away."""
        if line.strip() != "subscribe" or self._subscribe is None:
            reason = "subscribe takes no arguments" if self._subscribe else "subscribe is not available"
            conn.sendall(f"{EXIT_OTHER} {reason}\n".encode("utf-8"))
            return
        with self._subscribers_lock:
            if self._subscribers >= _MAX_SUBSCRIBERS:
                conn.sendall(f"{EXIT_OTHER} too many subscribers\n".encode("utf-8"))
                return
            self._subscribers += 1
        subscription = None
        try:
            subscription = self._subscribe()
            conn.settimeout(_CLIENT_TIMEOUT)
            events: list[dict] = [subscription.initial]
            while not self._stopping.is_set():
                for event in events:
                    conn.sendall(json.dumps(event, separators=(",", ":")).encode("utf-8") + b"\n")
                events = []
                got = subscription.get(0.25)
                if got is not None:
                    events.append(got)
                    continue
                # Idle: has the client hung up?  (Nothing is expected from it.)
                readable, _, _ = select.select([conn], [], [], 0)
                if readable and conn.recv(1, socket.MSG_PEEK) == b"":
                    break
        except OSError:
            pass  # the client went away
        finally:
            if subscription is not None:
                subscription.close()
            with self._subscribers_lock:
                self._subscribers -= 1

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
    "status": "Print one JSON snapshot: this device, the hub, the known devices (online or "
    "not, with colours and rules) and the pause state.",
    "subscribe": "Stream JSON lines: a snapshot, then roster, flow, hub and rules events, "
    "until interrupted. Flow events cover only this device's own traffic.",
    "rules": "'rules get' prints the rules; 'rules set send|receive DEVICE-ID on|off' changes "
    "one (every device is on by default).",
    "pair": "'pair list' prints the devices waiting to join (JSON). Approving one is "
    "'clipsync approve', which asks for its code.",
    "group": "'group list' prints the devices of the group (JSON), 'group revoke ID' removes one. "
    "For people: 'clipsync devices' and 'clipsync revoke'.",
    "pause": "'pause on' stops all syncing (nothing sent, incoming ignored), 'pause off' "
    "resumes, 'pause status' tells which. It survives a restart.",
}


def _run_subscribe(path: Path | None) -> int:
    """Print the daemon's event stream until it ends or the user interrupts."""
    path = socket_path() if path is None else path
    if path is None:
        sys.stderr.write("clipsync subscribe: daemon not running (XDG_RUNTIME_DIR is not set)\n")
        return EXIT_NOT_RUNNING
    try:
        conn = _connect(path, _CLIENT_TIMEOUT)
    except (FileNotFoundError, ConnectionRefusedError):
        sys.stderr.write("clipsync subscribe: daemon not running\n")
        return EXIT_NOT_RUNNING
    except OSError as exc:
        sys.stderr.write(f"clipsync subscribe: control socket error: {type(exc).__name__}\n")
        return EXIT_OTHER
    try:
        conn.sendall(b"subscribe\n")
        conn.settimeout(None)
        reader = conn.makefile("r", encoding="utf-8", newline="\n")
        first = True
        for text in reader:
            if first and text[:1].isdigit():  # an error reply ("4 message"), not an event
                sys.stderr.write(f"clipsync subscribe: {text.partition(' ')[2]}")
                return EXIT_OTHER
            first = False
            sys.stdout.write(text)
            sys.stdout.flush()
    except (KeyboardInterrupt, BrokenPipeError):
        pass
    except OSError as exc:
        sys.stderr.write(f"clipsync subscribe: {type(exc).__name__}\n")
        return EXIT_OTHER
    finally:
        conn.close()
    return EXIT_OK


def run_cli(argv: Sequence[str]) -> int:
    """``clipsync <command> ...``; ``argv[0]`` is the command name."""
    command = argv[0]
    parser = argparse.ArgumentParser(
        prog=f"clipsync {command}",
        description=_HELP[command],
        epilog="Exit codes: 0 ok, 2 daemon not running, "
        "3 clipboard empty (send only), 4 other error.",
    )
    parser.add_argument("--socket", help=f"control socket (default: ${SOCKET_ENV} or the runtime dir)")
    if command in ("rules", "pause", "pair", "group"):
        parser.add_argument("words", nargs="+", metavar="WORD", help=_HELP[command])
    try:
        args = parser.parse_args(list(argv[1:]))
    except SystemExit as exc:
        # argparse would exit 2, which here means "daemon not running".
        return EXIT_OK if exc.code in (0, None) else EXIT_OTHER

    path = Path(args.socket) if args.socket else None
    if command == "subscribe":
        return _run_subscribe(path)
    line = " ".join([command, *getattr(args, "words", [])])
    code, message = request(line, path)
    if code != EXIT_OK:
        sys.stderr.write(f"clipsync {command}: {message}\n")
    elif command in _PRINTS_REPLY and message:
        sys.stdout.write(message + "\n")
    return code
