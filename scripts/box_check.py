#!/usr/bin/env python3
"""Check the hub from a member machine: does it accept the real token?

Reads the address, group and token from the filled hub config, joins the group as
a throwaway device that never hubs and never sends a clip, and expects a roster.
A wrong token must be refused.  No secret is printed.

    python3 scripts/box_check.py [--config FILE] [--url ws://HOST:PORT/]

Exit 0 = PASS, 1 = FAIL.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from meshcore.link import ws_connect  # noqa: E402
from meshcore.messages import (  # noqa: E402
    CONTROL_ROSTER,
    Hello,
    decode_control,
    encode_hello_message,
)

DEFAULT_CONFIG = Path.home() / ".config/clipsync/box/relay.toml"
DEVICE_ID = "box-check"


async def join(url: str, token: str, group_id: str) -> None:
    """Return once the hub lists us in the group's roster; raise otherwise."""
    async with ws_connect(url, token, open_timeout=10) as ws:
        hello = Hello(device_id=DEVICE_ID, name="Box check", will_hub=False, group_id=group_id)
        await ws.send(encode_hello_message(hello))
        while True:
            message = await asyncio.wait_for(ws.recv(), 10)
            if not isinstance(message, str):
                continue  # the group's stored (encrypted) value
            kind, payload = decode_control(message)
            if kind == CONTROL_ROSTER and any(h.device_id == DEVICE_ID for h in payload):
                return


async def check(url: str, token: str, group_id: str) -> int:
    """Check that the hub accepts the token and refuses a wrong one; return the exit code."""
    try:
        await join(url, token, group_id)
    except Exception as exc:  # noqa: BLE001 - type only: a message could carry headers
        print(f"FAIL: no roster from {url} for group {group_id} ({type(exc).__name__})")
        return 1
    print(f"PASS: hub {url} accepted the token and listed us in group {group_id}")
    try:
        await join(url, "wrong-" + "x" * 40, group_id)
    except Exception:  # noqa: BLE001 - any refusal is what we want
        print("PASS: a wrong token is refused")
        return 0
    print("FAIL: the hub accepted a wrong token")
    return 1


def main(argv: list[str] | None = None) -> int:
    """Command line entry point."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--url", help="override ws://bind:port/ from the config")
    args = parser.parse_args(argv)
    try:
        data = tomllib.loads(args.config.expanduser().read_text(encoding="utf-8"))
        group = data["serve_groups"][0]
        group_id, token = group["id"], group["token"]
        url = args.url or f"ws://{data['bind']}:{data['port']}/"
    except (OSError, ValueError, KeyError, IndexError) as exc:
        print(f"FAIL: cannot read the hub config {args.config} ({type(exc).__name__})")
        return 1
    if "CHANGE-ME" in token:
        print("FAIL: the config still has a placeholder token")
        return 1
    return asyncio.run(check(url, token, group_id))


if __name__ == "__main__":
    sys.exit(main())
