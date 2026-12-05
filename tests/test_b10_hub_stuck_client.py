"""B10: ``HubServer.stop()`` must not leave a stuck client connected.

A client that never reads nor answers the close frame was left ``ESTABLISHED`` after
``stop()`` on websockets 13+ (its ``server.connections`` lists open connections only,
so the abort step found nothing to abort). The hub's process lives on after a
failback, so that member believed it still had a hub.
"""

from __future__ import annotations

import base64
import os
import socket
import time

import pytest

from meshcore.hub import HubServer

TOKEN = "b10-test-token"


def _upgraded_socket(port: int) -> socket.socket:
    """A WebSocket client by hand: it completes the handshake and then does nothing."""
    sock = socket.create_connection(("127.0.0.1", port), timeout=5)
    key = base64.b64encode(os.urandom(16)).decode()
    sock.sendall(
        (
            "GET / HTTP/1.1\r\nHost: x\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n"
            f"Authorization: Bearer {TOKEN}\r\n\r\n"
        ).encode()
    )
    head = b""
    while not head.endswith(b"\r\n\r\n"):
        byte = sock.recv(1)
        assert byte, "closed during the handshake"
        head += byte
    assert b" 101 " in head.split(b"\r\n")[0]
    return sock


def _closed_by_the_hub(sock: socket.socket, within: float = 3.0) -> bool:
    """True if end of stream (or a reset) arrives after whatever is still buffered."""
    deadline = time.monotonic() + within
    sock.settimeout(0.1)
    while time.monotonic() < deadline:
        try:
            if not sock.recv(65536):
                return True
        except ConnectionResetError:
            return True
        except TimeoutError:
            continue
    return False


@pytest.mark.parametrize("backlog", [False, True], ids=["idle", "with-unread-data"])
def test_stop_cuts_off_a_client_that_never_answers(backlog: bool):
    hub = HubServer(token=TOKEN, port=0)
    hub.start()
    try:
        client = _upgraded_socket(hub.port)
        try:
            deadline = time.monotonic() + 5
            while not hub._clients and time.monotonic() < deadline:
                time.sleep(0.01)
            if backlog:
                for _ in range(20):
                    hub.broadcast(b"x" * 500_000)
            hub.stop()
            assert _closed_by_the_hub(client), "still connected after stop()"
        finally:
            client.close()
    finally:
        hub.stop()
