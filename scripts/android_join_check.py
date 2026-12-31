#!/usr/bin/env python3
"""Check the app's join, key change and removal against real meshcore nodes, on loopback.

Starts a relay hub and one member of a throwaway group, runs the command after ``--`` (the
Kotlin JoinInteropTest) and plays the laptop's part: approve the code, remove a device while
the app is connected, once more while it is away, and at last remove the app itself.

    PYTHONPATH=. .venv-3.12/bin/python scripts/android_join_check.py -- ./android/gradlew \\
        -p android --offline testDebugUnitTest --tests '*JoinInteropTest' --rerun

Exit status is the command's, or 1 if the Python side did not get to the end. Prints no secret.
"""

from __future__ import annotations

import os
import secrets
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from clipsync.protocol import ClipMessage, encode_frame, text_payload  # noqa: E402
from clipsync.state_transport import MeshStateTransport  # noqa: E402
from meshcore.config import GroupConfig, MeshConfig, RelayConfig  # noqa: E402
from meshcore.crypto import PrivateKey, new_group_key  # noqa: E402
from meshcore.members import Identity  # noqa: E402
from meshcore.node import Node  # noqa: E402
from meshcore.pairing import make_info, parse_info  # noqa: E402
from tests.ports import free_port  # noqa: E402


def main(argv: list[str]) -> int:
    if "--" not in argv:
        sys.stderr.write(__doc__ or "")
        return 2
    token, port = secrets.token_urlsafe(32), free_port()
    with tempfile.TemporaryDirectory() as tmp:
        steps = Path(tmp) / "steps"
        steps.mkdir()
        box = Node(MeshConfig(
            device_id="box", name="Box", token="unused", role="relay",
            serve_groups=(GroupConfig("join-check", token),), bind="127.0.0.1", port=port,
            state_dir=f"{tmp}/box",
        ))
        laptop = Node(MeshConfig(
            device_id="laptop", name="Laptop", token=token, group_id="join-check", e2e_key=new_group_key(),
            bind="127.0.0.1", port=free_port(), heartbeat=0.3, debounce=0.0, state_dir=f"{tmp}/laptop",
            kind="laptop", relay=RelayConfig(f"ws://127.0.0.1:{port}/", "box"),
        ))
        laptop.enable_pairing()
        transport = MeshStateTransport(laptop)
        box.start()
        laptop.start()
        command = subprocess.Popen(
            argv[argv.index("--") + 1 :],
            env=dict(os.environ, CLIPSYNC_JOIN_URL=f"ws://127.0.0.1:{port}/", CLIPSYNC_JOIN_DIR=str(steps)),
        )

        def wait(what: str, check):
            end = time.monotonic() + 90
            while time.monotonic() < end and command.poll() is None:
                value = check()
                if value:
                    print(f"python: {what}", flush=True)
                    return value
                time.sleep(0.05)
            raise RuntimeError(f"never happened: {what}")

        def told(step: str):
            return lambda: (steps / step).exists()

        def remove_another(name: str) -> None:
            """Put a device in the list and take it out again: the group gets a new key."""
            other = Identity(PrivateKey(), PrivateKey())
            laptop._add_to_list(parse_info(make_info(
                device_id=name, name=name, kind="laptop", role="device",
                sign=other.sign.public, box=other.box.public,
            )))
            laptop.revoke(name)
            time.sleep(1.5)  # it reconnects about a second after the removal

        def on_new_key():
            return laptop.hub_id == "box" and laptop.connected

        def clip(number: int, text: str) -> None:
            transport.send(encode_frame(ClipMessage(origin="laptop", seq=number, payload=text_payload(text))))

        done = False
        try:
            wait("the app shows a code", told("code"))
            room = wait("the app is waiting", laptop.pair_requests)[0]["room"]
            laptop.approve_join(room, (steps / "code").read_text())
            wait("the app is connected", told("connected"))
            remove_another("lost-phone")
            wait("the app has the second key", told("rekeyed"))
            wait("the laptop is back", on_new_key)
            clip(1, "with the second key")
            wait("the app is away", told("away"))
            remove_another("lost-laptop")
            wait("the laptop is back", on_new_key)
            (steps / "changed-while-away").touch()
            wait("the app caught up", told("back"))
            clip(2, "with the third key")
            time.sleep(1.0)
            laptop.revoke("tab")
            done = True
        except Exception as exc:  # noqa: BLE001 - reported; the nodes still have to stop
            print(f"python: {type(exc).__name__}: {exc}")
        finally:
            code = command.wait(timeout=90)
            laptop.stop()
            box.stop()
    print(f"command exit {code}; python side {'finished' if done else 'NOT finished'}")
    return code or (0 if done else 1)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
