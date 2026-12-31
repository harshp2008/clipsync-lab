"""Generic WebSocket client link for meshcore."""

from __future__ import annotations

import asyncio
import collections
import contextlib
import logging
import socket
import struct
import threading
import time
from http import HTTPStatus
from typing import Any, Callable

try:
    import fcntl
    import termios
except ImportError:  # not a Unix system
    fcntl = termios = None  # type: ignore[assignment]

import websockets

from meshcore.coming import decode_coming
from meshcore.config import DEFAULT_MAX_FRAME_BYTES
from meshcore.delivery import decode_ack
from meshcore.messages import (
    CONTROL_ACK_READY,
    CONTROL_CLIP_ACK,
    CONTROL_CLIP_HELD,
    COMING_TYPES,
    CONTROL_LEAVING,
    CONTROL_GROUP_HEAD,
    CONTROL_GROUP_HELLO,
    CONTROL_GROUP_LOG,
    CONTROL_PAIR_MSG,
    CONTROL_PAIR_WAITING,
    CONTROL_ROSTER,
    CONTROL_STATUS_FLOW,
    CONTROL_STATUS_ROSTER,
    Hello,
    decode_control,
    encode_hello_message,
    encode_leaving,
    unwrap_data_envelope,
)
from meshcore.status import decode_status

logger = logging.getLogger("meshcore.link")

# Upper bound on Link.close(): the worker's own teardown takes about 1 s.
CLOSE_JOIN_TIMEOUT_S = 5.0

# Link.alive() gives a connection up when the hub's machine has sent nothing at all, not
# even a TCP acknowledgement, for the whole wait for a pong. A shorter wait decides nothing:
# acknowledgements may be delayed, and a lost packet is normally sent again within this.
STALL_MIN_S = 1.5
# An upload the hub's machine has not acknowledged anything of for this long is not moving.
UPLOAD_STALL_S = 5.0

# -- websockets compatibility -------------------------------------------------
#
# Every difference between the legacy API (10.4, Ubuntu's package) and the
# ``websockets.asyncio`` API (13+, Debian trixie ships 15.0.1) is handled here;
# hub.py imports these helpers. They live in this module because the frozen
# dependency tests allow websockets imports only in hub.py and link.py.

try:
    from websockets.asyncio.client import connect as _ws_connect
    from websockets.asyncio.server import serve as _ws_serve

    _NEW_API = True
except ImportError:  # websockets < 13
    _ws_connect = websockets.connect
    _ws_serve = websockets.serve
    _NEW_API = False

# websockets 15 started honouring proxy environment variables. The hub is always
# a direct LAN/tailnet/loopback peer, and older releases never used a proxy.
_NO_PROXY: dict[str, Any] = (
    {"proxy": None} if int(websockets.__version__.split(".")[0]) >= 15 else {}
)


def ws_connect(url: str, token: str, **kwargs: Any) -> Any:
    """Open a client connection authenticated with a Bearer ``token``."""
    headers = {"Authorization": f"Bearer {token}"}
    if _NEW_API:
        return _ws_connect(url, additional_headers=headers, **_NO_PROXY, **kwargs)
    return _ws_connect(url, extra_headers=headers, **kwargs)


def ws_connect_open(url: str, **kwargs: Any) -> Any:
    """Open a client connection without a token (a new device's ``/pair`` request)."""
    if _NEW_API:
        return _ws_connect(url, **_NO_PROXY, **kwargs)
    return _ws_connect(url, **kwargs)


def _bare_path(path: str | None) -> str:
    return (path or "/").split("?", 1)[0]


def ws_serve(
    handler: Callable[..., Any],
    *,
    authorize: Callable[[str | None], bool],
    open_paths: frozenset[str] = frozenset(),
    **kwargs: Any,
) -> Any:
    """Serve ``handler``, answering 403 when ``authorize(header)`` is false.

    A request for one of ``open_paths`` needs no token; the handler must check it
    itself (:func:`ws_path`).
    """
    if _NEW_API:

        def process_request(connection: Any, request: Any) -> Any:
            if _bare_path(request.path) in open_paths:
                return None
            if authorize(request.headers.get("Authorization")):
                return None
            return connection.respond(HTTPStatus.FORBIDDEN, "")

    else:

        async def process_request(path: str, request_headers: Any) -> Any:
            if _bare_path(path) in open_paths:
                return None
            if authorize(request_headers.get("Authorization")):
                return None
            return (HTTPStatus.FORBIDDEN, [], b"")

    return _ws_serve(handler, process_request=process_request, **kwargs)


def ws_path(ws: Any) -> str:
    """The path of a server-side connection, without its query."""
    path = ws.request.path if _NEW_API else getattr(ws, "path", "/")
    return _bare_path(path)


def ws_remote_host(ws: Any) -> str:
    """The peer's IP address of a server-side connection ("" when unknown)."""
    address = getattr(ws, "remote_address", None)
    if isinstance(address, (tuple, list)) and address:
        return str(address[0])
    return ""


def ws_refused_status(exc: BaseException) -> int | None:
    """The HTTP status of a refused handshake (403 from a hub that predates ``/pair``)."""
    status = getattr(exc, "status_code", None)  # legacy InvalidStatusCode
    if status is None:
        response = getattr(exc, "response", None)  # 13+ InvalidStatus
        status = getattr(response, "status_code", None)
    return int(status) if isinstance(status, int) else None


def ws_limit_size(ws: Any, max_size: int) -> None:
    """Lower the largest message one server-side connection may send (``/pair``)."""
    protocol = getattr(ws, "protocol", None)
    if _NEW_API and protocol is not None and hasattr(protocol, "max_size"):
        protocol.max_size = max_size
    elif hasattr(ws, "max_size"):
        ws.max_size = max_size


def ws_auth_header(ws: Any) -> str:
    """Return the Authorization header of a server-side connection."""
    headers = ws.request.headers if _NEW_API else ws.request_headers
    return headers.get("Authorization", "")


def ws_is_open(ws: Any) -> bool:
    """True while the connection is in the OPEN state."""
    state = getattr(ws, "state", None)
    return state is not None and state.name == "OPEN"


def ws_is_closed(ws: Any) -> bool:
    """True once the connection is in the CLOSED state."""
    state = getattr(ws, "state", None)
    return state is not None and state.name == "CLOSED"


def tcp_quiet_s(ws: Any) -> float | None:
    """Seconds since the peer's machine last sent anything on this connection.

    Counts bare TCP acknowledgements, so an upload that is moving is never quiet, however
    long its pong has to wait behind it. Linux only; ``None`` where it cannot be read.
    """
    transport = getattr(ws, "transport", None)
    sock = transport.get_extra_info("socket") if transport is not None else None
    if sock is None or not hasattr(socket, "TCP_INFO"):
        return None
    try:
        raw = sock.getsockopt(socket.IPPROTO_TCP, socket.TCP_INFO, 60)
        # struct tcp_info: 8 one-byte fields, then 32-bit ones; the 12th and 13th of those
        # are tcpi_last_data_recv and tcpi_last_ack_recv, in milliseconds.
        last_data, last_ack = struct.unpack_from("=II", raw, 8 + 4 * 11)
    except (OSError, struct.error):
        return None
    return min(last_data, last_ack) / 1000.0


def bytes_leaving(ws: Any) -> int:
    """Bytes sent on this connection that the peer's machine has not received yet (0 when
    it cannot be read)."""
    transport = getattr(ws, "transport", None)
    if transport is None:
        return 0
    queued = transport.get_write_buffer_size()
    sock = transport.get_extra_info("socket")
    if fcntl is None or sock is None:
        return queued
    try:
        raw = fcntl.ioctl(sock.fileno(), termios.TIOCOUTQ, b"\0" * 4)
    except (OSError, ValueError):
        return queued
    return queued + struct.unpack("=i", raw)[0]


__all__ = [
    "Link",
    "LinkError",
    "probe_hub",
    "relay_url",
]


def _cancel_pending_tasks(loop: asyncio.AbstractEventLoop) -> None:
    """Cancel and drain tasks left on a loop that is about to close."""
    if loop.is_closed():
        return
    pending = [task for task in asyncio.all_tasks(loop) if not task.done()]
    if not pending:
        return
    for task in pending:
        task.cancel()
    with contextlib.suppress(Exception):
        loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))


class LinkError(Exception):
    """Transport or protocol error in a meshcore Link."""


def relay_url(port: int, host: str = "127.0.0.1") -> str:
    """Return the WebSocket URL for the given host and port."""
    return f"ws://{host}:{port}/"


def probe_hub(
    url: str, token: str, timeout: float, on_refused: Callable[[], None] | None = None
) -> bool:
    """Return True when the hub answers an authenticated handshake within ``timeout``.

    The probe performs a real WebSocket connect and immediately closes it, so
    the hub never sees an invalid upgrade and does not log a failed handshake
    for every election round. The whole operation is bounded by ``timeout``, so
    the election's probe-timeout semantics are unchanged. Kept here so the
    probe has one named seam and its timeout is easy to test. ``on_refused`` is called
    when a hub is there but does not accept the token.
    """
    async def _connect_and_close() -> None:
        ws = await ws_connect(
            url,
            token,
            max_size=DEFAULT_MAX_FRAME_BYTES,
            ping_interval=None,
            open_timeout=timeout,
            close_timeout=timeout,
        )
        await ws.close()

    try:
        asyncio.run(asyncio.wait_for(_connect_and_close(), timeout))
        return True
    except Exception as exc:
        if on_refused is not None and ws_refused_status(exc) == 403:
            on_refused()
        return False


def _coerce_frame(frame: Any) -> bytes:
    """Coerce bytes-like objects to bytes."""
    if isinstance(frame, (bytes, bytearray, memoryview)):
        return bytes(frame)
    raise LinkError(f"Expected bytes-like frame, got {type(frame).__name__}")


class Link:
    """Synchronous transport client connected to a HubServer."""

    def __init__(
        self,
        url: str,
        token: str,
        *,
        hello: Hello | None = None,
        max_frame_bytes: int = DEFAULT_MAX_FRAME_BYTES,
        reconnect: bool = True,
        reconnect_delay: float = 0.2,
        connect_timeout: float = 5.0,
        thread_name: str = "meshcore-link",
        on_roster: Callable[[list[Hello]], None] | None = None,
        on_payload: Callable[[str | None, bytes], None] | None = None,
        on_connected: Callable[[], None] | None = None,
        on_status: Callable[[dict[str, Any]], None] | None = None,
        on_ack: Callable[[dict[str, Any]], None] | None = None,
        keepalive: float | None = None,
        on_pair: Callable[[dict[str, Any]], None] | None = None,
        on_refused: Callable[[], None] | None = None,
        on_coming: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self._url: str = url
        # pair_waiting and pair_msg from the hub (meshcore.rendezvous), passed on as they are.
        self._on_pair: Callable[[dict[str, Any]], None] | None = on_pair
        # The hub is there but does not take the token. Must not wait.
        self._on_refused: Callable[[], None] | None = on_refused
        # Seconds between pings, to notice a connection that is dead without a close.
        self._keepalive: float | None = keepalive
        self._on_ack: Callable[[dict[str, Any]], None] | None = on_ack
        # Early signal (meshcore.coming): coming_ready, state_coming and state_dropped.
        self._on_coming: Callable[[dict[str, Any]], None] | None = on_coming
        self._token: str = token
        self._hello: Hello | None = hello
        self._max_frame_bytes: int = max_frame_bytes
        self._reconnect: bool = reconnect
        self._reconnect_delay: float = reconnect_delay
        self._connect_timeout: float = connect_timeout
        self._thread_name: str = thread_name
        self._on_roster: Callable[[list[Hello]], None] | None = on_roster
        self._on_payload: Callable[[str | None, bytes], None] | None = on_payload
        self._on_connected: Callable[[], None] | None = on_connected
        self._on_status: Callable[[dict[str, Any]], None] | None = on_status

        self._roster: list[Hello] = []
        self._roster_lock = threading.Lock()
        self._connected: bool = False
        self._closed: bool = False
        self._inbox: collections.deque[bytes] = collections.deque()
        self._inbox_lock = threading.Lock()
        self._lifecycle_lock = threading.RLock()

        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._ws: Any = None
        self._send_lock: asyncio.Lock | None = None
        self._connected_event = threading.Event()
        self._connect_error: BaseException | None = None

    @property
    def url(self) -> str:
        """The WebSocket server URL."""
        return self._url

    @property
    def connected(self) -> bool:
        """Whether the link is currently connected to the hub."""
        ws = self._ws
        return (
            self._connected
            and ws is not None
            and ws_is_open(ws)
            and not self._closed
        )

    @property
    def roster(self) -> list[Hello]:
        """The last received roster."""
        with self._roster_lock:
            return list(self._roster)

    def set_on_roster(self, callback: Callable[[list[Hello]], None] | None) -> None:
        """Set or update the callback for roster updates."""
        self._on_roster = callback

    def set_on_payload(self, callback: Callable[[str | None, bytes], None] | None) -> None:
        """Set or update the callback for incoming app payloads."""
        self._on_payload = callback

    def set_on_status(self, callback: Callable[[dict[str, Any]], None] | None) -> None:
        """Set or update the callback for status events (roster and flow) from the hub."""
        self._on_status = callback

    def set_on_connected(self, callback: Callable[[], None] | None) -> None:
        """Set or update the callback invoked after successful connection/hello."""
        self._on_connected = callback

    def __enter__(self) -> Link:
        self.connect()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: Any,
    ) -> None:
        self.close()

    def connect(self) -> None:
        """Connect to the hub server.

        Starts the background event loop, performs the authenticated handshake,
        and waits until connected. Raises LinkError on initial failure or timeout.
        """
        if self.connected:
            return

        with self._lifecycle_lock:
            if self._thread is not None and self._thread.is_alive():
                self.close()

            self._closed = False
            self._connected_event = threading.Event()
            self._connect_error = None
            self._thread = threading.Thread(
                target=self._run_loop,
                name=self._thread_name,
                daemon=True,
            )
            self._thread.start()

        ok = self._connected_event.wait(timeout=self._connect_timeout)
        if not ok:
            self.close()
            raise LinkError(
                f"Connection timed out after {self._connect_timeout}s"
            )

        if self._connect_error is not None:
            err = self._connect_error
            self.close()
            raise LinkError(f"Connection failed: {err}") from err

    def close(self) -> None:
        """Close connection and stop reconnecting.

        Idempotent.
        """
        with self._lifecycle_lock:
            if self._closed and self._thread is None:
                return
            self._closed = True
            self._connected = False

            # Best-effort leaving notification
            if (
                self._hello is not None
                and self._ws is not None
                and self._loop is not None
                and self._loop.is_running()
            ):
                try:
                    leaving_msg = encode_leaving()
                    future = asyncio.run_coroutine_threadsafe(
                        self._ws.send(leaving_msg), self._loop
                    )
                    future.result(timeout=0.1)
                except Exception:
                    pass

            loop = self._loop
            if loop is not None and loop.is_running():
                # Pass loop and socket: if the worker is busy, this runs after
                # close() has already cleared them from self.
                loop.call_soon_threadsafe(self._cancel_tasks, loop, self._ws)

            # Never join without a bound: if the worker is stuck in a callback
            # that waits for something our caller holds, giving up releases the
            # caller and lets the worker finish. The thread is a daemon and its
            # loop exits once it is no longer self._thread.
            thread = self._thread
            if (
                thread is not None
                and thread.is_alive()
                and thread is not threading.current_thread()
            ):
                thread.join(timeout=CLOSE_JOIN_TIMEOUT_S)
                if thread.is_alive():
                    logger.error(
                        "link to %s did not close within %.0f s; abandoning its thread",
                        self._url,
                        CLOSE_JOIN_TIMEOUT_S,
                    )

            self._thread = None
            self._loop = None
            self._ws = None

    def drop(self) -> None:
        """Abort the connection without a close handshake; the link then reconnects."""
        loop, ws = self._loop, self._ws
        if loop is None or ws is None or not loop.is_running():
            return

        def abort() -> None:
            transport = getattr(ws, "transport", None)
            if transport is not None:
                transport.abort()

        with contextlib.suppress(RuntimeError):
            loop.call_soon_threadsafe(abort)

    @property
    def uploading(self) -> bool:
        """True while something sent is still leaving this device, and moving."""
        ws = self._ws
        if ws is None or not self.connected or bytes_leaving(ws) == 0:
            return False
        quiet = tcp_quiet_s(ws)
        return quiet is not None and quiet < UPLOAD_STALL_S

    def alive(self, timeout: float) -> bool:
        """True when the hub answers a ping on this connection within ``timeout``.

        False does not mean the hub is gone: the pong may be waiting behind a large frame.
        But a connection on which nothing at all arrived meanwhile is dropped, so that it
        reconnects at once when the network is back. After an outage TCP itself waits
        about as long again as the outage lasted before it sends anything (B53).
        """
        loop, ws = self._loop, self._ws
        if not self.connected or loop is None or ws is None or self._is_loop_thread():
            return False
        check = self._async_alive(ws, timeout)
        try:
            future = asyncio.run_coroutine_threadsafe(check, loop)
        except RuntimeError:  # the loop has just closed
            check.close()
            return False
        try:
            # The margin is for a worker that is busy in a callback.
            return future.result(timeout + 0.5)
        except Exception:
            future.cancel()
            return False

    async def _async_alive(self, ws: Any, timeout: float) -> bool:
        async def ping() -> None:
            await (await ws.ping())

        started = time.monotonic()
        try:
            await asyncio.wait_for(ping(), timeout)
            return True
        except asyncio.TimeoutError:
            waited = time.monotonic() - started
        except Exception:
            return False
        quiet = tcp_quiet_s(ws)
        if waited >= STALL_MIN_S and quiet is not None and quiet >= waited:
            logger.info("nothing heard from the hub for %.0f s: reconnecting", quiet)
            self.drop()
        return False

    @staticmethod
    def _cancel_tasks(loop: asyncio.AbstractEventLoop, ws: Any) -> None:
        if ws is not None:
            with contextlib.suppress(Exception):
                if hasattr(ws, "transport") and ws.transport is not None:
                    ws.transport.close()
        for task in asyncio.all_tasks(loop):
            task.cancel()

    def _is_loop_thread(self) -> bool:
        return threading.current_thread() is self._thread

    def send(self, frame: bytes | bytearray | memoryview) -> None:
        """Send an opaque frame to the hub.

        Preserves call order. Raises LinkError if disconnected or oversized.
        """
        frame_bytes = _coerce_frame(frame)
        if len(frame_bytes) > self._max_frame_bytes:
            raise LinkError(
                f"Frame size ({len(frame_bytes)} bytes) exceeds max_frame_bytes ({self._max_frame_bytes})"
            )
        if not self.connected or self._ws is None or self._loop is None:
            raise LinkError("Link is disconnected")

        try:
            if self._is_loop_thread():
                self._loop.create_task(self._async_send(frame_bytes))
            else:
                future = asyncio.run_coroutine_threadsafe(
                    self._async_send(frame_bytes), self._loop
                )
                future.result(timeout=self._connect_timeout)
        except LinkError:
            raise
        except Exception as exc:
            raise LinkError(f"Send failed: {exc}") from exc

    def send_control(self, text: str) -> None:
        """Send a text control frame to the hub.

        Preserves call order. Raises LinkError if disconnected.
        """
        if not isinstance(text, str):
            raise LinkError(f"Expected str for control frame, got {type(text).__name__}")
        if not self.connected or self._ws is None or self._loop is None:
            raise LinkError("Link is disconnected")

        try:
            if self._is_loop_thread():
                self._loop.create_task(self._async_send_text(text))
            else:
                future = asyncio.run_coroutine_threadsafe(
                    self._async_send_text(text), self._loop
                )
                future.result(timeout=self._connect_timeout)
        except LinkError:
            raise
        except Exception as exc:
            raise LinkError(f"Send failed: {exc}") from exc

    async def _async_send_text(self, text: str) -> None:
        assert self._send_lock is not None
        async with self._send_lock:
            ws = self._ws
            if ws is None or not ws_is_open(ws):
                raise LinkError("Link is disconnected")
            await ws.send(text)

    async def _async_send(self, frame: bytes) -> None:
        assert self._send_lock is not None
        async with self._send_lock:
            ws = self._ws
            if ws is None or not ws_is_open(ws):
                raise LinkError("Link is disconnected")
            await ws.send(frame)

    def recv(self) -> list[bytes]:
        """Drain and return all queued payload frames in FIFO order.

        Only frames that arrived while no ``on_payload`` callback was set are queued:
        a frame given to the callback is not kept (B81).
        Raises LinkError if disconnected.
        """
        if not self.connected:
            raise LinkError("Link is disconnected")
        with self._inbox_lock:
            frames = list(self._inbox)
            self._inbox.clear()
            return frames

    def _run_loop(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        self._send_lock = asyncio.Lock()
        try:
            loop.run_until_complete(self._connection_loop())
        except asyncio.CancelledError:
            pass
        finally:
            _cancel_pending_tasks(loop)
            # close() cancels every task, and that can land on this one.
            # CancelledError is not an Exception and would kill the thread.
            with contextlib.suppress(Exception, asyncio.CancelledError):
                loop.run_until_complete(loop.shutdown_asyncgens())
            loop.close()
            if self._loop is loop:
                self._loop = None

    async def _connection_loop(self) -> None:
        first_attempt = True
        me = threading.current_thread()

        while not self._closed and self._thread is me:
            ws = None
            try:
                ws = await ws_connect(
                    self._url,
                    self._token,
                    max_size=self._max_frame_bytes,
                    ping_interval=self._keepalive,
                    # Generous: a pong waits behind a large frame on a slow link.
                    ping_timeout=None if self._keepalive is None else 2 * self._keepalive,
                    # A dead link cannot answer the close either: do not wait long for it.
                    close_timeout=10.0 if self._keepalive is None else min(10.0, 2 * self._keepalive),
                    open_timeout=self._connect_timeout,
                )
                self._ws = ws
                self._connected = True

                if self._hello is not None:
                    hello_msg = encode_hello_message(self._hello)
                    await ws.send(hello_msg)

                if self._on_connected is not None:
                    try:
                        self._on_connected()
                    except Exception:
                        pass

                if first_attempt:
                    first_attempt = False
                    self._connected_event.set()

                async for message in ws:
                    if self._closed:
                        break
                    if isinstance(message, str):
                        try:
                            msg_type, payload = decode_control(message)
                        except ValueError:
                            continue

                        if msg_type == CONTROL_ROSTER:
                            with self._roster_lock:
                                self._roster = list(payload)
                            if self._on_roster is not None:
                                try:
                                    self._on_roster(list(payload))
                                except Exception:
                                    pass
                        elif msg_type in (CONTROL_STATUS_ROSTER, CONTROL_STATUS_FLOW):
                            event = decode_status(msg_type, payload)
                            if event is not None and self._on_status is not None:
                                try:
                                    self._on_status(event)
                                except Exception:
                                    pass
                        elif msg_type in (CONTROL_ACK_READY, CONTROL_CLIP_HELD, CONTROL_CLIP_ACK):
                            ack = decode_ack(msg_type, payload)
                            if ack is not None and self._on_ack is not None:
                                try:
                                    self._on_ack(ack)
                                except Exception:
                                    pass
                        elif msg_type in (
                            CONTROL_PAIR_WAITING, CONTROL_PAIR_MSG,
                            CONTROL_GROUP_HEAD, CONTROL_GROUP_LOG, CONTROL_GROUP_HELLO,
                        ):
                            if self._on_pair is not None:
                                try:
                                    self._on_pair(payload)
                                except Exception:
                                    pass
                        elif msg_type in COMING_TYPES:
                            coming = decode_coming(msg_type, payload)
                            if coming is not None and self._on_coming is not None:
                                try:
                                    self._on_coming(coming)
                                except Exception:
                                    pass
                        elif msg_type == CONTROL_LEAVING:
                            break
                    else:
                        raw_bytes = bytes(message)
                        sender_id, payload_bytes = unwrap_data_envelope(raw_bytes)
                        on_payload = self._on_payload
                        if on_payload is not None:
                            # B81: a frame given to the callback is not also queued
                            # for recv(). The Node never calls recv(), so every clip a
                            # member received stayed in memory until the link closed.
                            try:
                                on_payload(sender_id, payload_bytes)
                            except Exception:
                                pass
                        else:
                            with self._inbox_lock:
                                self._inbox.append(payload_bytes)
            except Exception as exc:
                if self._on_refused is not None and ws_refused_status(exc) == 403:
                    self._on_refused()
                if first_attempt:
                    first_attempt = False
                    self._connect_error = exc
                    self._connected_event.set()
                    break
            finally:
                self._connected = False
                self._ws = None
                if ws is not None:
                    with contextlib.suppress(BaseException):
                        await asyncio.wait_for(
                            asyncio.shield(ws.close()), timeout=1.0
                        )

            if self._closed or not self._reconnect or self._thread is not me:
                break

            try:
                await asyncio.sleep(self._reconnect_delay)
            except asyncio.CancelledError:
                break
