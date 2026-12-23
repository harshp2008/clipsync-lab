"""A real network drop on loopback, without root (test helper, Linux only).

A TCP MD5 key set on one end of a connection makes the kernel throw away every segment
that is not signed with it, in both directions, until the key is removed. The other end
sees what it sees when Wi-Fi goes away: no reset, no error, TCP's own growing pauses
between resends. The same key on a listening socket swallows new connections.
"""

from __future__ import annotations

import socket
import struct
from contextlib import contextmanager
from typing import Any, Iterable, Iterator

import pytest

_TCP_MD5SIG = 14


def _set_key(sock: Any, key: bytes) -> None:
    address = struct.pack("=H2x4s", socket.AF_INET, socket.inet_aton("127.0.0.1"))
    sock.setsockopt(
        socket.IPPROTO_TCP,
        _TCP_MD5SIG,
        address.ljust(128, b"\0") + struct.pack("=BBHi", 0, 0, len(key), 0) + key.ljust(80, b"\0"),
    )


@contextmanager
def network_drop(socks: Iterable[Any]) -> Iterator[None]:
    """Nothing gets through ``socks`` (one end only of each connection) in the block."""
    blocked = []
    try:
        for sock in socks:
            try:
                _set_key(sock, b"dropped")
            except OSError as exc:
                pytest.skip(f"this kernel cannot fake a network drop: {exc}")
            blocked.append(sock)
        yield
    finally:
        for sock in blocked:
            try:
                _set_key(sock, b"")
            except OSError:
                pass  # closed meanwhile


def hub_sockets(hub: Any, *device_ids: str) -> list[Any]:
    """The hub's listening sockets and its ends of these devices' connections."""
    found = list(hub._server.sockets)
    for ws, hello in list(hub._hello_by_ws.items()):
        if hello.device_id in device_ids:
            found.append(ws.transport.get_extra_info("socket"))
    return found
