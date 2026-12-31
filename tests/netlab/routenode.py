"""One device of the network lab running the real meshcore ``Node`` (plan Part 1b-d).

Unlike ``benchnode.py`` (the research prototype), this is the product code: a member with a
relay, configured peers, the election, delivery acks and ``route = "auto"`` or ``"hub"``.
Driven over stdin/stdout with one JSON object per line, inside a lab namespace.

Modes: ``relay`` (a ``HubServer`` with no key, like the TV box) and ``member``.
Commands: ``{"cmd": "publish", "seq": 1, "size": 2000000, "to": null}``, ``{"cmd": "status"}``,
``{"cmd": "quit"}``. Events: ``ready``, ``sent``, ``got`` (each applied item, with its seq,
author and SHA-256), ``direct`` (each direct send's result), ``status``, ``error``, ``bye``.
Times are ``time.monotonic()``: one clock for every namespace on the machine.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import tempfile
import threading
import time
from typing import Any

from meshcore.addressing import Address
from meshcore.config import GroupConfig, MeshConfig, PeerConfig, RelayConfig
from meshcore.coordination import StateVersion
from meshcore.hub import HubServer
from meshcore.node import Node
from meshcore.status import KnownDevices

GROUP = "netlab"
KEY = "clip"
MAX_PAYLOAD = 16 * 1024 * 1024
MAX_FRAME = 32 * 1024 * 1024

_out_lock = threading.Lock()


def emit(event: str, **fields: Any) -> None:
    line = json.dumps({"ev": event, "t": time.monotonic(), **fields}, separators=(",", ":"))
    with _out_lock:
        sys.stdout.write(line + "\n")
        sys.stdout.flush()


def parse_peer(text: str) -> PeerConfig:
    """``name=host:port:kind`` (kind: lan or tailnet)."""
    name, rest = text.split("=", 1)
    host, port, kind = rest.rsplit(":", 2)
    return PeerConfig(device_id=name, name=name.upper(),
                      addresses=(Address(kind=kind, host=host, port=int(port)),))


class Member:
    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        self.state_dir = tempfile.mkdtemp(prefix=f"netlab-{args.name}-", dir=args.state_root)
        self.node = Node(MeshConfig(
            device_id=args.name, name=args.name.upper(), group_id=GROUP, token=args.token,
            e2e_key=args.key, relay=RelayConfig(address=args.relay, device_id="box"),
            bind=args.listen, port=args.port, peers=tuple(parse_peer(p) for p in args.peer),
            heartbeat=1.0, missed_pongs=3, probe_timeout=1.0, debounce=args.debounce,
            state_dir=self.state_dir, route=args.route, hub_is_fast=args.hub_is_fast,
            max_state_payload_bytes=MAX_PAYLOAD, max_frame_bytes=MAX_FRAME,
        ))
        self.node.enable_acks()
        self.node.on_item(self._on_item)
        self.node.on_status(self._on_status)
        self._stop = threading.Event()

    def _on_item(self, key: str, version: StateVersion, payload: bytes) -> None:
        seq = int.from_bytes(payload[:8], "big")
        emit("got", seq=seq, author=version.author, sha=hashlib.sha256(payload).hexdigest(),
             size=len(payload))
        self.node.ack_state(version)

    def _on_status(self, event: dict[str, Any]) -> None:
        if event.get("event") == "direct":
            emit("direct", **{k: v for k, v in event.items() if k != "event"})

    def _tick(self) -> None:
        while not self._stop.wait(0.05):
            try:
                self.node.tick_delivery()
            except Exception as exc:  # noqa: BLE001
                emit("error", where="tick", error=repr(exc))

    def start(self) -> None:
        self.node.start()
        threading.Thread(target=self._tick, daemon=True).start()
        emit("ready", name=self.args.name, pid=os.getpid())

    def publish(self, seq: int, size: int, to: list[str] | None) -> None:
        payload = seq.to_bytes(8, "big") + os.urandom(max(0, size - 8))
        emit("sent", seq=seq, sha=hashlib.sha256(payload).hexdigest(), size=len(payload))
        mime = "image/png" if size > 64 * 1024 else "text/plain"
        self.node.publish_state(KEY, payload, to=to, mime=mime)

    def status(self) -> dict[str, Any]:
        n = self.node
        return {"connected": n.connected, "hub": n.hub_id, "is_hub": n.is_hub,
                "roster": [h.device_id for h in n.roster()],
                "unconfirmed": n.unconfirmed is not None,
                "hub_acks": n._hub_acks, "ack_v": n._hub_ack_version}  # noqa: SLF001

    def stop(self) -> None:
        self._stop.set()
        self.node.stop()
        shutil.rmtree(self.state_dir, ignore_errors=True)


class Relay:
    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        self.hub = HubServer(
            groups=(GroupConfig(GROUP, args.token),), host=args.listen, port=args.port,
            max_frame_bytes=MAX_FRAME, known_by_group={GROUP: KnownDevices()},
            hub_role="relay", status_id="box", status_name="Box",
        )

    def start(self) -> None:
        self.hub.start()
        emit("ready", name=self.args.name, pid=os.getpid())

    def status(self) -> dict[str, Any]:
        reg = self.hub._state_registers.get(GROUP)  # noqa: SLF001
        entry = reg.get(KEY) if reg is not None else None
        stored = None
        if entry is not None and entry.frame_bytes is not None:
            from meshcore.messages import decode_state_frame_ex
            frame = decode_state_frame_ex(entry.frame_bytes)
            stored = {"author": frame.version.author, "direct": frame.direct}
        return {"roster": [h.device_id for h in self.hub.roster(GROUP)], "stored": stored}

    def stop(self) -> None:
        self.hub.stop()


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--name", required=True)
    p.add_argument("--mode", choices=("relay", "member"), required=True)
    p.add_argument("--token", required=True)
    p.add_argument("--key", default=None)
    p.add_argument("--listen", required=True)
    p.add_argument("--port", type=int, default=48765)
    p.add_argument("--relay", default=None, help="host:port of the relay (member)")
    p.add_argument("--peer", action="append", default=[], help="name=host:port:kind")
    p.add_argument("--route", default="auto", choices=("auto", "hub"))
    p.add_argument("--hub-is-fast", action="store_true")
    p.add_argument("--debounce", type=float, default=2.0)
    p.add_argument("--state-root", default=None, help="parent folder of the state dir (the lab removes it)")
    args = p.parse_args(argv)
    dev: Member | Relay = Member(args) if args.mode == "member" else Relay(args)
    dev.start()
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            cmd = json.loads(line)
            what = cmd.get("cmd")
            if what == "publish" and isinstance(dev, Member):
                dev.publish(int(cmd["seq"]), int(cmd["size"]), cmd.get("to"))
            elif what == "status":
                emit("status", name=args.name, **dev.status())
            elif what == "quit":
                break
        except Exception as exc:  # noqa: BLE001
            emit("error", where="command", error=repr(exc))
    dev.stop()
    emit("bye", name=args.name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
