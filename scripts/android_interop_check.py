#!/usr/bin/env python3
"""Check the Kotlin hub client against the real Python hub and daemon, on loopback.

Starts a relay hub on an ephemeral port and one member daemon with a fake clipboard
(the real one is never touched), makes throwaway secrets, then runs the command given
after ``--`` with the connection settings in its environment:

    python3 scripts/android_interop_check.py -- ./android/gradlew -p android \\
        testDebugUnitTest --tests '*InteropTest' --rerun

Exit status is the command's, or 1 if the Python side did not receive everything.
"""

from __future__ import annotations

import os
import secrets
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from cryptography.fernet import Fernet

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from clipsync.clipboard import FakeClipboard  # noqa: E402
from clipsync.config import DaemonConfig  # noqa: E402
from clipsync.daemon import ClipboardDaemon  # noqa: E402
from clipsync.protocol import image_payload, text_payload  # noqa: E402
from clipsync.state_transport import MeshStateTransport  # noqa: E402
from meshcore.config import GroupConfig, MeshConfig, RelayConfig  # noqa: E402
from meshcore.hub import HubServer  # noqa: E402
from meshcore.node import Node  # noqa: E402
from tests.ports import free_port  # noqa: E402

sys.path.insert(0, str(ROOT / "scripts"))
from gen_wire_vectors import stored_png  # noqa: E402

# Real PNGs. About 2 MB phone -> laptop (big frames through the hub), a small one back.
PHONE_IMAGE = stored_png(800, 830)
LAPTOP_IMAGE = stored_png(64, 40)
# (text the phone sends, image the phone sends, reply: text or PNG bytes)
EXPECTED = [
    ("from kotlin tile \U0001f4cb", None, "ack tile"),
    ("from kotlin service", None, "ack service"),
    (None, PHONE_IMAGE, LAPTOP_IMAGE),
    ("got laptop image", None, "ack done"),
]


def main(argv: list[str]) -> int:
    if "--" not in argv:
        sys.stderr.write(__doc__ or "")
        return 2
    command = argv[argv.index("--") + 1 :]
    token = secrets.token_urlsafe(32)
    key = Fernet.generate_key().decode("ascii")
    hub = HubServer(groups=(GroupConfig("family-a", token),), host="127.0.0.1", port=0)
    hub.start()
    with tempfile.TemporaryDirectory() as state_dir:
        node = Node(
            MeshConfig(
                device_id="laptop",
                name="Laptop",
                group_id="family-a",
                token=token,
                e2e_key=key,
                relay=RelayConfig(address=f"127.0.0.1:{hub.port}"),
                bind="127.0.0.1",
                port=free_port(),
                heartbeat=0.2,
                debounce=0.2,
                state_dir=state_dir,
            )
        )
        clipboard = FakeClipboard()
        daemon = ClipboardDaemon(
            DaemonConfig(device_id="laptop", token=token),
            clipboard=clipboard,
            transport=MeshStateTransport(node),
        )
        # The early signal (incoming feed): the phone announces its image before the upload.
        incoming: list[dict] = []
        publish = daemon.incoming._publish

        def record(event: dict) -> None:
            incoming.append(dict(event))
            publish(event)

        daemon.incoming._publish = record
        try:
            daemon.connect()
            clipboard.set_payload(text_payload("from python नमस्ते"))
            deadline = time.monotonic() + 10
            while node.state_stats.sent < 1 and time.monotonic() < deadline:
                daemon.poll_once()
                time.sleep(0.05)
            phone_image = Path(state_dir) / "phone.png"
            laptop_image = Path(state_dir) / "laptop.png"
            phone_image.write_bytes(PHONE_IMAGE)
            laptop_image.write_bytes(LAPTOP_IMAGE)
            env = dict(
                os.environ,
                CLIPSYNC_INTEROP_URL=f"ws://127.0.0.1:{hub.port}/",
                CLIPSYNC_INTEROP_TOKEN=token,
                CLIPSYNC_INTEROP_KEY=key,
                CLIPSYNC_INTEROP_PHONE_IMAGE=str(phone_image),
                CLIPSYNC_INTEROP_LAPTOP_IMAGE=str(laptop_image),
            )
            process = subprocess.Popen(command, env=env)
            seen = 0
            deadline = time.monotonic() + 900
            while process.poll() is None and time.monotonic() < deadline:
                daemon.poll_once()
                if seen < len(EXPECTED):
                    text, data, reply = EXPECTED[seen]
                    got = clipboard.payload
                    if got is not None and (got.text, got.data) == (text, data):
                        kind = f"{got.mime}, {got.size_bytes} bytes"
                        print(f"python received item {seen + 1} of {len(EXPECTED)}: {kind}", flush=True)
                        # Give a one-shot sender time to disconnect before replying.
                        time.sleep(0.3)
                        if isinstance(reply, bytes):
                            clipboard.set_payload(image_payload(reply, "image/png"))
                        else:
                            clipboard.set_payload(text_payload(reply))
                        seen += 1
                time.sleep(0.05)
            if process.poll() is None:
                process.kill()
            code = process.wait()
            deadline = time.monotonic() + 3
            while node.unconfirmed is not None and time.monotonic() < deadline:
                daemon.poll_once()
                time.sleep(0.05)
            confirmed = node.unconfirmed is None
            print(f"command exit {code}; python received {seen} of {len(EXPECTED)}")
            print(f"python's last clip confirmed by the phone: {'yes' if confirmed else 'no'}")
            phone_image = [
                e for e in incoming if e.get("kind") == "image" and e["from"]["id"] == "phone"
            ]
            states = [e["state"] for e in phone_image]
            announced = bool(states) and states[0] == "sending" and states[-1] == "arrived"
            print(f"incoming feed for the phone's image: {' -> '.join(states) or 'nothing'}")
            ok = seen == len(EXPECTED) and confirmed and announced
            return code if code != 0 else (0 if ok else 1)
        finally:
            daemon.close()
            hub.stop()


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
