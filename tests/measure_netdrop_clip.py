"""Measure how long a clip takes after a network drop (not a test; run by hand).

    .venv-3.12/bin/python -m tests.measure_netdrop_clip 75 100

A box hub and two members ("laptop", "phone") on loopback, default timings (heartbeat
10 s, 3 missed pongs, probe 2 s, debounce 30 s). The laptop's network is dropped with
tests/netdrop.py (its connection and the box's listening socket), the phone copies one
second before the drop ends, and the script prints how long after the network came back
the laptop had the clip, and which hub it was on during the drop. Content-free output.
"""

from __future__ import annotations

import sys
import tempfile
import threading
import time

from meshcore.config import MeshConfig, RelayConfig
from meshcore.hub import HubServer
from meshcore.node import Node
from tests.netdrop import hub_sockets, network_drop

TOKEN = "netdrop-measure-token"


def wait_until(predicate, timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return bool(predicate())


def measure(drop_s: float, state_dir: str) -> tuple[float | None, str]:
    box = HubServer(token=TOKEN, port=0)
    box.start()
    nodes = []
    try:
        for device_id in ("laptop", "phone"):
            node = Node(
                MeshConfig(
                    device_id=device_id,
                    name=device_id,
                    token=TOKEN,
                    bind="127.0.0.1",
                    port=0,
                    relay=RelayConfig(f"127.0.0.1:{box.port}"),
                    state_dir=f"{state_dir}/{drop_s}-{device_id}",
                )
            )
            node.start()
            nodes.append(node)
        laptop, phone = nodes
        for node in nodes:
            assert wait_until(lambda: node.connected and node.hub_id == "relay", 15), "no start"
        arrived = threading.Event()
        laptop.on_state(lambda key, author, payload: arrived.set())
        hubs_seen: set[str] = set()
        with network_drop(hub_sockets(box, "laptop")):
            start = time.monotonic()
            while time.monotonic() - start < drop_s - 1.0:
                hubs_seen.add(str(laptop.hub_id))
                time.sleep(0.2)
            phone.publish_state("clipboard", b"copied on the phone during the drop")
            time.sleep(1.0)
            hubs_seen.add(str(laptop.hub_id))
        back = time.monotonic()
        if not arrived.wait(120.0):
            return None, ",".join(sorted(hubs_seen))
        return time.monotonic() - back, ",".join(sorted(hubs_seen))
    finally:
        for node in nodes:
            node.stop()
        box.stop()


def main(argv: list[str]) -> int:
    drops = [float(a) for a in argv] or [75.0, 100.0]
    with tempfile.TemporaryDirectory(prefix="netdrop-measure-") as state_dir:
        for drop_s in drops:
            took, hubs = measure(drop_s, state_dir)
            shown = "not within 120 s" if took is None else f"{took:.2f} s"
            print(f"drop {drop_s:.0f} s: clip on the laptop {shown} after the network was back "
                  f"(laptop's hub during the drop: {hubs})", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
