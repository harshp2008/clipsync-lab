#!/usr/bin/env python3
"""Configure the DEBUG app on a USB phone from a laptop daemon config.

Reads the hub address, group, token and E2E key from the laptop's TOML file and hands
them to the app's debug-only ``DebugConfigActivity`` over adb.  The token and the key
are never printed, and nothing is written anywhere.  They go to the phone's shell over
standard input: a command given to ``adb shell`` is written to the phone's system log
(B32).  (On the phone they are still arguments of ``am`` for the moment it runs: use
throwaway test values.)

    python3 scripts/phone_configure.py ~/.config/clipsync/phone-test.toml --serial SERIAL
    python3 scripts/phone_configure.py ... --check     # show the non-secret values only

The hub address is the config's ``[relay] address`` when it has one (a member's ``bind`` is
its own listen address, not the hub: B34), else its ``bind`` and ``port``.

With ``--fallback-config`` (the laptop's own TOML) the phone gets two addresses, the first
config's hub first and the fallback's own ``bind`` second.  The app's ``urls`` already takes several
addresses and cycles through them, so it reaches the laptop when the box is away.  The
fallback must be in the same group with the same token and key.
"""

from __future__ import annotations

import argparse
import ipaddress
import shlex
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from clipsync.config import ConfigError, load_config  # noqa: E402
from meshcore.addressing import parse_address  # noqa: E402

ACTIVITY = "app.clipsync.android/.DebugConfigActivity"


def _reachable_address(bind: str) -> bool:
    """True for an address another device can connect to (not wildcard, not loopback)."""
    try:
        address = ipaddress.ip_address(bind)
    except ValueError:
        return bool(bind) and bind.lower() != "localhost"
    return not (address.is_unspecified or address.is_loopback)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("config", help="the laptop daemon's TOML file")
    parser.add_argument("--serial", help="adb device serial")
    parser.add_argument("--device-id", default="phone", help="the phone's device id")
    parser.add_argument(
        "--fallback-config",
        help="a second daemon TOML (the laptop's): its address is sent after the first one",
    )
    parser.add_argument("--check", action="store_true", help="do not touch the phone")
    args = parser.parse_args(argv)

    try:
        config = load_config(str(Path(args.config).expanduser()))
    except ConfigError as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return 2
    if not (config.bind and config.port and config.token and config.e2e_key and config.group_id):
        print("the config needs bind, port, group_id, token and e2e_key", file=sys.stderr)
        return 2

    if config.relay is not None:
        # The same address the member daemon itself connects to.
        try:
            hub = parse_address(config.relay.address)
        except ValueError as exc:
            print(f"config error: relay address: {exc}", file=sys.stderr)
            return 2
        host, url = hub.host, hub.websocket_url
    else:
        host, url = config.bind, f"ws://{config.bind}:{config.port}/"
    if not _reachable_address(host):
        print(
            f"the hub address {host} is not reachable from a phone "
            "(give the config a [relay] address or a tailnet bind address)",
            file=sys.stderr,
        )
        return 2
    urls = [url]
    if args.fallback_config:
        try:
            fallback = load_config(str(Path(args.fallback_config).expanduser()))
        except ConfigError as exc:
            print(f"fallback config error: {exc}", file=sys.stderr)
            return 2
        if not (fallback.bind and fallback.port):
            print("the fallback config needs bind and port", file=sys.stderr)
            return 2
        if not _reachable_address(fallback.bind):
            print(
                f"the fallback address {fallback.bind} is not reachable from a phone "
                "(use the laptop's tailnet address)",
                file=sys.stderr,
            )
            return 2
        if (fallback.group_id, fallback.token, fallback.e2e_key) != (
            config.group_id,
            config.token,
            config.e2e_key,
        ):
            print("the fallback config must have the same group, token and e2e_key", file=sys.stderr)
            return 2
        fallback_url = f"ws://{fallback.bind}:{fallback.port}/"
        if fallback_url != url:
            urls.append(fallback_url)
    print(f"hub {' then '.join(urls)}, group {config.group_id}, device id {args.device_id}")
    if args.check:
        print("token and e2e_key are present (not shown)")
        return 0

    extras = {
        "urls": ",".join(urls),
        "token": config.token,
        "e2e_key": config.e2e_key,
        "device_id": args.device_id,
        "group_id": config.group_id,
    }
    remote = ["am", "start", "-n", ACTIVITY]
    for name, value in extras.items():
        remote += ["--es", name, value]
    command = ["adb"] + (["-s", args.serial] if args.serial else [])
    # adb joins the arguments into one phone-side shell line: quote each of them.
    command += ["shell"]
    script = shlex.join(remote) + "\n"
    try:
        # Output is captured and not shown: an error message could repeat the line.
        done = subprocess.run(command, input=script.encode(), capture_output=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as exc:
        print(f"adb failed: {type(exc).__name__}", file=sys.stderr)
        return 1
    if done.returncode != 0 or b"Error" in done.stdout + done.stderr:
        print(f"adb or am failed (exit {done.returncode}); is the debug build installed?", file=sys.stderr)
        return 1
    print("sent. Expected in logcat: clipsync: debug config saved, sync started")
    return 0


if __name__ == "__main__":
    sys.exit(main())
