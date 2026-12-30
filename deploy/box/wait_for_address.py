#!/usr/bin/env python3
"""Wait until an IPv4 address is assigned to this machine (B33).

At boot the tailnet address appears some time after tailscaled starts; the hub
cannot bind to it before that.  Binding port 0 succeeds only once the address
exists.  Exit 0 when it does, 1 after the timeout.

    python3 wait_for_address.py ADDRESS TIMEOUT_SECONDS
"""

from __future__ import annotations

import socket
import sys
import time


def main(argv: list[str]) -> int:
    """Command line entry point (``ADDRESS TIMEOUT``)."""
    address, timeout = argv[0], float(argv[1])
    deadline = time.monotonic() + timeout
    while True:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                sock.bind((address, 0))
            return 0
        except OSError as exc:
            if time.monotonic() >= deadline:
                print(f"address {address} is still not usable: {exc}", file=sys.stderr)
                return 1
        time.sleep(1.0)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
