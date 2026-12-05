"""B30: a device that hands the hub role back must not keep clients on its own server.

A client that does not take part in the election (the Android app) moves only when its
connection drops. Left connected to a device that is no longer the hub, it synced with
nobody. Seen on a real phone after a failback.
"""

from __future__ import annotations

import base64
import os
import socket
import time

from meshcore.node import Node
from tests.acceptance.test_meshcore_hub import (
    TOKEN,
    NodeView,
    build_cluster,
    stop_all,
    wait_until,
)


def _client(port: int) -> socket.socket:
    """A WebSocket client by hand: handshake, then only listens."""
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


def _told_to_leave(sock: socket.socket, within: float) -> bool:
    """True if a close frame (or the end of the stream) arrives."""
    deadline = time.monotonic() + within
    sock.settimeout(0.05)
    buffer = b""
    while time.monotonic() < deadline:
        try:
            chunk = sock.recv(65536)
        except TimeoutError:
            continue
        except ConnectionResetError:
            return True
        if not chunk:
            return True
        buffer += chunk
        while len(buffer) >= 2:  # server frames are not masked
            length, start = buffer[1] & 0x7F, 2
            if length == 126:
                length, start = int.from_bytes(buffer[2:4], "big"), 4
            elif length == 127:
                length, start = int.from_bytes(buffer[2:10], "big"), 10
            if len(buffer) < start + length:
                break
            if buffer[0] & 0x0F == 0x8:
                return True
            buffer = buffer[start + length :]
    return False


def test_handing_the_hub_back_disconnects_the_clients_of_the_old_hub():
    cluster = build_cluster([{"device_id": "n0", "perm": 0}, {"device_id": "n1", "perm": 1}])
    preferred_config, fallback = cluster.configs[0], cluster.nodes[1]
    del cluster.nodes[0]  # the preferred device is away at first
    try:
        fallback.start()
        assert wait_until(lambda: fallback.is_hub)
        client = _client(cluster.ports[1])
        try:
            assert not _told_to_leave(client, 0.4), "dropped while this device is the hub"
            preferred = NodeView(Node(preferred_config))
            cluster.nodes.append(preferred)
            preferred.start()
            assert wait_until(lambda: fallback.hub_id == "n0", timeout=8.0)
            assert _told_to_leave(client, 5.0), "left connected to a device that is not the hub"
        finally:
            client.close()
        # The listener stays: other members still probe this device.
        _client(cluster.ports[1]).close()
    finally:
        stop_all(cluster)
