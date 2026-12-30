"""DEBUG logging must not print the group token, the key or a clip (docs/security.md)."""

from __future__ import annotations

import logging
import time
from pathlib import Path

from cryptography.fernet import Fernet

from meshcore.config import MeshConfig, RelayConfig
from meshcore.hub import HubServer
from meshcore.node import Node
from tests.ports import free_port

TOKEN = "claims-token-7f3a9c1e5b2d8f4a6c0e"


def wait_until(predicate, timeout: float = 8.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


def test_debug_logging_never_prints_the_token_the_key_or_a_clip(caplog, tmp_path: Path) -> None:
    """``--log-level DEBUG`` used to print ``Authorization: Bearer <token>`` (websockets)."""
    caplog.set_level(logging.DEBUG)
    # conftest.py quiets this one for the whole session; --log-level DEBUG does not.
    caplog.set_level(logging.DEBUG, logger="websockets")
    key = Fernet.generate_key().decode("ascii")
    clip = b"Ocelot-Basalt-58 copied text"
    with HubServer(token=TOKEN, host="127.0.0.1", port=0) as hub:
        nodes = [
            Node(
                MeshConfig(
                    device_id=name,
                    name=name,
                    token=TOKEN,
                    e2e_key=key,
                    relay=RelayConfig(address=f"127.0.0.1:{hub.port}"),
                    bind="127.0.0.1",
                    port=free_port(),
                    heartbeat=0.2,
                    debounce=0.2,
                    state_dir=str(tmp_path / name),
                )
            )
            for name in ("one", "two")
        ]
        try:
            for node in nodes:
                node.start()
            assert wait_until(lambda: all(node.hub_id == "relay" for node in nodes))
            nodes[0].publish_state("clipboard", clip)
            assert wait_until(lambda: nodes[1].get_state("clipboard") == clip)
        finally:
            for node in nodes:
                node.stop()

    assert caplog.records, "nothing was logged, so this test shows nothing"
    assert TOKEN not in caplog.text
    assert key not in caplog.text
    assert clip.decode() not in caplog.text
