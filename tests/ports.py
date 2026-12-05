"""Loopback TCP ports for tests that must name a port before binding it.

The old helper bound port 0, read the number and closed the socket. The number
came from the kernel's ephemeral range, so another socket (a client connecting
out, another port-0 bind, even a reconnecting client connecting to itself) could
take it before the node under test did: ``Errno 98``, about once in a dozen runs
under load.

Ports here come from below that range, so the kernel never hands them out by
itself, and each one is reserved for the life of the process through an abstract
unix socket, so parallel test runs cannot pick the same one. Linux only.
"""

from __future__ import annotations

import random
import socket

_LOW, _HIGH = 20000, 30000  # ip_local_port_range starts at 32768
_reservations: list[socket.socket] = []
_random = random.SystemRandom()


def free_port(host: str = "127.0.0.1") -> int:
    """Return a port that nothing is using and no other test process will get."""
    for _ in range(2000):
        port = _random.randrange(_LOW, _HIGH)
        reservation = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        try:
            reservation.bind(f"\0clipsync-test-port-{port}")
            with socket.socket() as probe:
                probe.bind((host, port))
        except OSError:
            reservation.close()
            continue
        _reservations.append(reservation)
        return port
    raise RuntimeError(f"no free port in {_LOW}-{_HIGH}")
