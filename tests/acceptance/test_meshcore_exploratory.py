"""Exploratory phase-2a check: copy made during a hub failover.

This is **not** part of the frozen acceptance gate. It is marked ``exploratory`` and
its result is reported in ``docs/orchestrator/REPORT.md``. It asks the design's own
question: when the hub has died but the replacement is not up yet, does a clipboard
copy survive and arrive after recovery?

Owner: orchestrator (frozen with the contract; never edited during the job).
"""

from __future__ import annotations

import socket
import threading
import time

import pytest

from clipsync.clipboard import FakeClipboard
from clipsync.config import DaemonConfig
from clipsync.daemon import ClipboardDaemon
from clipsync.state_transport import MeshStateTransport
from clipsync.protocol import text_payload
from meshcore.config import MeshConfig, PeerConfig
from meshcore.node import Node
from tests.ports import free_port

TOKEN = "phase2a-exploratory-token"
# The copy must happen after the old hub dies and before the new one takes over.
# That window is the debounce, which has to outlast a slow daemon.close() on a
# loaded machine (0.2 s did not).
FAILOVER_WINDOW_S = 5.0
DEADLINE_S = 30.0


def wait_until(predicate, timeout: float = DEADLINE_S) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return bool(predicate())


def pump_until(daemons, predicate, timeout: float = DEADLINE_S) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        for daemon in daemons:
            daemon.poll_once()
        if predicate():
            return True
        time.sleep(0.01)
    return bool(predicate())


@pytest.mark.exploratory
def test_copy_during_failover_is_delivered_after_recovery() -> None:
    ids = ["n0", "n1", "n2"]
    ports = [free_port() for _ in range(3)]
    nodes = []
    # A dead machine accepts nothing. An in-process stop() keeps listening while it
    # closes its clients, so a member can reconnect to the dying hub (websockets
    # 10.4: stop() then takes 5 s). This flag makes n0 unreachable as it dies.
    n0_dead = threading.Event()
    for i, device_id in enumerate(ids):
        peers = tuple(
            PeerConfig(
                device_id=other,
                name=other.upper(),
                address=f"127.0.0.1:{ports[j]}",
                perm=j,
            )
            for j, other in enumerate(ids)
            if j != i
        )
        nodes.append(
            Node(
                MeshConfig(
                    device_id=device_id,
                    name=device_id.upper(),
                    token=TOKEN,
                    perm=i,
                    bind="127.0.0.1",
                    port=ports[i],
                    peers=peers,
                    heartbeat=0.02,
                    missed_pongs=2,
                    probe_timeout=1.0,
                    debounce=FAILOVER_WINDOW_S,
                    # The link's own retry ignores can_reach, so keep it out of
                    # the way; the node still opens new links when it needs them.
                    reconnect_delay=DEADLINE_S * 4,
                    connect_timeout=1.0,
                ),
                can_reach=lambda _a, b: not (b == "n0" and n0_dead.is_set()),
            )
        )
    clips = [FakeClipboard() for _ in nodes]
    daemons = [
        ClipboardDaemon(
            DaemonConfig(device_id=node.device_id, token=TOKEN),
            clipboard=clip,
            transport=MeshStateTransport(node),
        )
        for node, clip in zip(nodes, clips)
    ]
    killer = threading.Thread(target=daemons[0].close, daemon=True)
    try:
        for daemon in daemons:
            daemon.connect()
        assert wait_until(lambda: all(node.hub_id == "n0" for node in nodes))

        # Kill the hub, then copy while the replacement is still being elected.
        n0_dead.set()
        killer.start()  # not waited for here: a slow stop() must not use up the window
        # n2's link thread may not have processed the close yet; a publish before
        # it has is written to a dead socket and is gone (event channel, no resend).
        assert wait_until(lambda: not nodes[2].connected)
        during_failover = text_payload("copied during the failover window")
        clips[2].set_payload(during_failover)
        assert nodes[1].hub_id != "n1", "new hub was already up; window missed"
        stats = daemons[2].poll_once()
        queued_during_failover = stats.queued

        assert wait_until(
            lambda: nodes[1].hub_id == "n1" and nodes[2].hub_id == "n1"
        ), [node.hub_id for node in nodes]
        delivered = pump_until(
            daemons[1:], lambda: clips[1].payload == during_failover
        )
        print(
            f"\nexploratory: queued_during_failover={queued_during_failover} "
            f"delivered={delivered}"
        )
        assert delivered, (
            "a copy taken after the hub died was lost during failover "
            f"(queued_during_failover={queued_during_failover})"
        )
    finally:
        if killer.ident is not None:
            killer.join(DEADLINE_S)
        for daemon in daemons:
            try:
                daemon.close()
            except Exception:  # noqa: BLE001
                pass
        for node in nodes:
            try:
                node.stop()
            except Exception:  # noqa: BLE001
                pass
