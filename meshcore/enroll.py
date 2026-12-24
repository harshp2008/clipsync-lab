"""The new device's side of joining: find hubs, open a request, run the exchange.

:func:`join` opens the same request on every candidate hub at once (``host:port``)
and takes the first approval that proves the code. A hub of an older build answers
403 on ``/pair``; that is reported, and the other candidates go on.

Finders (where candidates come from) are plain functions returning ``host:port``
strings: :func:`tailscale_candidates` today. A LAN or Bluetooth finder would be one
more such function (docs/design/easy-setup.md, section 7).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import shutil
import subprocess
from typing import Any, Callable, Iterable

from meshcore.crypto import PrivateKey
from meshcore.link import ws_connect_open, ws_refused_status
from meshcore.members import group_challenge
from meshcore.messages import CONTROL_GROUP_LOG, GROUP_PATH, PAIR_PATH
from meshcore.pairing import Joiner, PairingError, WrongCode

__all__ = ["JoinError", "catch_up", "join","tailscale_candidates"]

logger = logging.getLogger("meshcore.enroll")

DEFAULT_PORT = 48765
_CONNECT_TIMEOUT_S = 4.0


class JoinError(Exception):
    """Joining failed. The text is safe to show."""


def _url(candidate: str, path: str = PAIR_PATH) -> str:
    host = candidate.strip()
    for prefix in ("ws://", "wss://"):
        if host.startswith(prefix):
            host = host[len(prefix):]
    host = host.rstrip("/")
    if host.startswith("["):
        has_port = "]:" in host
    else:
        has_port = host.count(":") == 1
    if not has_port:
        host = f"{host}:{DEFAULT_PORT}"
    return f"ws://{host}{path}"


def tailscale_candidates(
    port: int = DEFAULT_PORT,
    run: Callable[[list[str]], str] | None = None,
) -> list[str]:
    """The online peers of this device's tailnet, as ``host:port`` (empty without Tailscale)."""
    if run is None:
        if shutil.which("tailscale") is None:
            return []

        def run(argv: list[str]) -> str:
            done = subprocess.run(argv, capture_output=True, timeout=5.0, check=False)
            return done.stdout.decode("utf-8", "replace")

    try:
        status = json.loads(run(["tailscale", "status", "--json"]))
    except (ValueError, OSError, subprocess.SubprocessError):
        return []
    peers = status.get("Peer") if isinstance(status, dict) else None
    out: list[str] = []
    for peer in (peers or {}).values():
        if not isinstance(peer, dict) or not peer.get("Online"):
            continue
        ips = [ip for ip in peer.get("TailscaleIPs") or [] if isinstance(ip, str) and "." in ip]
        if ips:
            out.append(f"{ips[0]}:{port}")
    return out


async def _one(
    url: str,
    joiner: Joiner,
    say: Callable[[str], None],
    refused: list[str],
) -> dict[str, Any] | None:
    try:
        ws = await ws_connect_open(
            url, open_timeout=_CONNECT_TIMEOUT_S, max_size=1 << 20, ping_interval=None
        )
    except Exception as exc:  # noqa: BLE001 - every failure means "not this one"
        if ws_refused_status(exc) == 403:
            refused.append(url)
        return None
    try:
        await ws.send(json.dumps(joiner.open_message(), separators=(",", ":")))
        logger.info("waiting on %s", url)
        async for text in ws:
            try:
                msg = json.loads(text)
            except (TypeError, ValueError):
                continue
            step = msg.get("step") if isinstance(msg, dict) else None
            if step == "accept":
                try:
                    answer = joiner.on_accept(msg)
                except WrongCode as exc:
                    say(f"a device tried a wrong code ({exc.left} tries left)")
                    await ws.send(json.dumps(joiner.reject_message()))
                    if exc.left <= 0:
                        raise
                    continue
                say("the code is right: receiving the group ...")
                await ws.send(json.dumps(answer))
            elif step == "grant":
                grant = joiner.on_grant(msg)
                await ws.send(json.dumps(joiner.done_message()))
                # Which hub answered, as host:port (not secret; for the new config).
                grant["reached"] = url.split("/")[2]
                return grant
        return None
    finally:
        await ws.close()


async def _join(
    urls: list[str], joiner: Joiner, say: Callable[[str], None], timeout: float
) -> dict[str, Any]:
    refused: list[str] = []
    tasks = [asyncio.ensure_future(_one(u, joiner, say, refused)) for u in urls]
    pending = set(tasks)
    try:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while pending:
            done, pending = await asyncio.wait(
                pending, timeout=max(0.0, deadline - loop.time()),
                return_when=asyncio.FIRST_COMPLETED,
            )
            if not done:
                raise JoinError("nobody approved the code in time: run the command again")
            for task in done:
                exc = task.exception()
                if isinstance(exc, PairingError):
                    raise JoinError(str(exc))
                if exc is not None:
                    logger.info("a hub connection failed: %s", type(exc).__name__)
                elif task.result() is not None:
                    return task.result()
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
    if refused:
        hosts = ", ".join(u.split("/")[2] for u in refused)
        raise JoinError(
            f"the hub at {hosts} is an older build without joining. Update it, or name a "
            "laptop of the group with --hub"
        )
    raise JoinError(
        "no clipsync hub answered at " + ", ".join(u.split("/")[2] for u in urls)
        + ". Name one with --hub HOST[:PORT] (a laptop of the group, or the box)"
    )


async def _catch_up(url: str, group_id: str, key: PrivateKey, entries: list[Any]) -> list[Any] | None:
    ws = await ws_connect_open(
        url, open_timeout=_CONNECT_TIMEOUT_S, max_size=1 << 24, ping_interval=None
    )
    try:
        nonce = json.loads(await ws.recv())["nonce"]
        await ws.send(json.dumps({
            "type": "group_auth", "v": 1, "group": group_id, "key": key.public,
            "sig": key.sign(group_challenge(group_id, nonce)),
        }))
        answer = json.loads(await ws.recv())
        theirs = answer.get("entries")
        if answer.get("type") != CONTROL_GROUP_LOG or not isinstance(theirs, list):
            return None
        longer = entries if len(entries) > len(theirs) else []
        with contextlib.suppress(Exception):  # a removed device has been hung up on
            await ws.send(json.dumps({"type": CONTROL_GROUP_LOG, "v": 1, "entries": longer}))
            await ws.recv()
        return theirs
    finally:
        await ws.close()


def catch_up(
    address: str, group_id: str, key: PrivateKey, entries: list[Any], *, timeout: float = 10.0
) -> list[Any] | None:
    """Exchange device lists with a hub that refuses this device's (old) token.

    Returns the hub's list, or ``None`` when the hub does not know this device. Raises on
    a connection that fails, an old build included.
    """
    return asyncio.run(asyncio.wait_for(_catch_up(_url(address, GROUP_PATH), group_id, key, entries), timeout))


def join(
    candidates: Iterable[str],
    joiner: Joiner,
    *,
    say: Callable[[str], None] = lambda _text: None,
) -> dict[str, Any]:
    """Wait for an approval on any of ``candidates``; return the opened grant.

    Blocks until the grant is in, the code expires, or every hub has gone away.
    """
    urls = list(dict.fromkeys(_url(c) for c in candidates if c.strip()))
    if not urls:
        raise JoinError("no hub to ask: name one with --hub HOST[:PORT]")
    return asyncio.run(_join(urls, joiner, say, joiner.remaining_s))
