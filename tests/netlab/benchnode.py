"""One device of the network lab (research: peer to peer or hub, 2026-12-31).

Runs inside a lab network namespace (``tests/netlab/lab.py``) and is driven over stdin/stdout
with one JSON object per line. It uses the real meshcore pieces and real clipsync frames, so a
clip costs what it costs in the daemon: clipsync frame (base64 image inside JSON), Fernet,
state frame, WebSocket.

Modes:

``relay``
    A meshcore ``HubServer`` with no device, like the TV box (it has no group key).
``member``
    A device that uses one hub: a ``Link`` to ``--hub``, publishing and receiving through it.
``mesh``
    A device in a full peer-to-peer mesh: its own ``HubServer`` (so it sends each clip itself,
    directly, to every peer that connects to it) and a ``Link`` to every peer in ``--peers``
    (so it gets theirs directly). With no ``--peers`` it is a member that is also the hub
    (``member-hub``: today's behaviour when the box is away and a laptop is elected).

Commands (stdin): ``{"cmd": "send", "seq": 1, "kind": "text"|"image", "size": 100}``,
``{"cmd": "status"}``, ``{"cmd": "cpu"}``, ``{"cmd": "quit"}``.
Events (stdout): ``ready``, ``sent``, ``recv``, ``status``, ``cpu``, ``error``.
Times are ``time.monotonic()``: one clock for every namespace on the machine.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import resource
import sys
import threading
import time
from typing import Any

from clipsync.protocol import ClipMessage, decode_frame, encode_frame, image_payload, text_payload
from meshcore.coordination import StateVersion
from meshcore.crypto import GroupCipher
from meshcore.hub import HubServer
from meshcore.link import Link
from meshcore.messages import (
    Hello,
    decode_state_frame_ex,
    encode_state_frame,
    encode_state_sync,
)

KEY = "clipboard"
GROUP = "netlab"

_out_lock = threading.Lock()


def emit(event: str, **fields: Any) -> None:
    line = json.dumps({"ev": event, **fields}, separators=(",", ":"))
    with _out_lock:
        sys.stdout.write(line + "\n")
        sys.stdout.flush()


def cpu_seconds() -> float:
    ru = resource.getrusage(resource.RUSAGE_SELF)
    return ru.ru_utime + ru.ru_stime


class Device:
    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        self.name: str = args.name
        self.cipher = GroupCipher(args.key) if args.mode != "relay" else None
        self.hub: HubServer | None = None
        self.links: list[Link] = []
        self._seq_seen: set[tuple[str, int]] = set()
        self._seen_lock = threading.Lock()
        self._counter = 0

    # -- start -------------------------------------------------------------------------

    def start(self) -> None:
        a = self.args
        if a.mode in ("relay", "mesh"):
            self.hub = HubServer(
                token=a.token,
                host=a.listen,
                port=a.port,
                device_id=None if a.mode == "relay" else self.name,
                name=self.name,
                group_id=GROUP,
                will_hub=True,
                on_state_won=self._on_hub_won if a.mode == "mesh" else None,
            )
            self.hub.start()
        hub_urls = [a.hub] if a.mode == "member" else list(a.peers or [])
        for url in hub_urls:
            self.links.append(self._connect(url))
        emit("ready", name=self.name, mode=a.mode, pid=os.getpid())

    def _connect(self, url: str, timeout: float = 30.0) -> Link:
        # The peers start at the same time: retry until the other side listens.
        end = time.monotonic() + timeout
        while True:
            link = Link(
                url,
                self.args.token,
                hello=Hello(device_id=self.name, name=self.name, will_hub=False, group_id=GROUP),
                reconnect=True,
                reconnect_delay=0.2,
                connect_timeout=10.0,
                thread_name=f"netlab-link-{self.name}",
                on_payload=self._on_payload,
            )
            link.set_on_connected(lambda link=link: self._on_connected(link))
            try:
                link.connect()
                return link
            except Exception:
                link.close()
                if time.monotonic() > end:
                    raise
                time.sleep(0.2)

    def _on_connected(self, link: Link) -> None:
        try:
            link.send_control(encode_state_sync())
        except Exception as exc:  # noqa: BLE001 - research tool: report, keep going
            emit("error", where="state_sync", error=str(exc))

    # -- receive -----------------------------------------------------------------------

    def _on_payload(self, _sender: str | None, payload: bytes) -> None:
        self._receive(payload, via="link")

    def _on_hub_won(self, _key: str, _version: StateVersion, _body: bytes, payload: bytes) -> None:
        # A member-hub applies what its clients publish, like the Node does.
        self._receive(payload, via="hub")

    def _receive(self, payload: bytes, via: str) -> None:
        try:
            frame = decode_state_frame_ex(payload)
            if frame.version.author == self.name:
                return
            assert self.cipher is not None
            clip = decode_frame(self.cipher.decrypt(frame.body))  # checks the content hash
        except Exception as exc:  # noqa: BLE001
            emit("error", where="receive", error=str(exc))
            return
        t = time.monotonic()
        seq = int(clip.seq)
        with self._seen_lock:
            dup = (clip.origin, seq) in self._seq_seen
            self._seq_seen.add((clip.origin, seq))
        emit(
            "recv",
            name=self.name,
            seq=seq,
            origin=clip.origin,
            t=t,
            via=via,
            dup=dup,
            frame_bytes=len(payload),
            frame_sha=hashlib.sha256(payload).hexdigest(),
        )

    # -- send --------------------------------------------------------------------------

    def send(self, seq: int, kind: str, size: int) -> None:
        if kind == "text":
            body = ("x" * size).encode()
            payload = text_payload(body.decode())
        else:
            # Random bytes: photos do not compress either.
            payload = image_payload(os.urandom(size), "image/png")
        t0 = time.monotonic()
        msg = ClipMessage(origin=self.name, seq=seq, payload=payload)
        assert self.cipher is not None
        cipher_body = self.cipher.encrypt(encode_frame(msg))
        self._counter += 1
        version = StateVersion(int(time.time() * 1000), self._counter, self.name)
        mime = "text/plain" if kind == "text" else "image/png"
        frame = encode_state_frame(KEY, version, cipher_body, mime=mime)
        t_built = time.monotonic()
        if self.args.mode == "mesh" and self.hub is not None:
            # Peer to peer: the device itself hands the frame to every peer connected to it.
            self.hub.submit_local_state(KEY, version, cipher_body, frame, group_id=GROUP)
        else:
            self.links[0].send(frame)
        emit(
            "sent",
            name=self.name,
            seq=seq,
            t=t0,
            t_built=t_built,
            t_handed=time.monotonic(),
            frame_bytes=len(frame),
            frame_sha=hashlib.sha256(frame).hexdigest(),
        )

    # -- status ------------------------------------------------------------------------

    def status(self) -> dict[str, Any]:
        info: dict[str, Any] = {"links_up": sum(1 for lk in self.links if lk.connected)}
        info["links"] = len(self.links)
        if self.hub is not None:
            hub = self.hub
            with hub._clients_lock:  # research tool: read the hub's own view
                info["hub_state_clients"] = len(hub._state_capable_ws)
        exts = []
        for lk in self.links:
            ws = lk._ws
            if ws is None:
                continue
            headers = getattr(getattr(ws, "response", None), "headers", None)
            if headers is None:
                headers = getattr(ws, "response_headers", None)
            exts.append(headers.get("Sec-WebSocket-Extensions") if headers is not None else None)
        info["ws_extensions"] = exts
        info["inbox_frames"] = sum(len(lk._inbox) for lk in self.links)
        return info

    def stop(self) -> None:
        for link in self.links:
            link.close()
        if self.hub is not None:
            self.hub.stop()


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--name", required=True)
    p.add_argument("--mode", choices=("relay", "member", "mesh"), required=True)
    p.add_argument("--token", required=True)
    p.add_argument("--key", default=None, help="Fernet key (not for relay)")
    p.add_argument("--listen", default="0.0.0.0")
    p.add_argument("--port", type=int, default=48765)
    p.add_argument("--hub", default=None, help="ws:// URL of the hub (member mode)")
    p.add_argument("--peers", nargs="*", default=None, help="ws:// URLs of the peers (mesh mode)")
    args = p.parse_args(argv)
    if args.mode != "relay" and not args.key:
        p.error("--key is required for member and mesh")
    if args.mode == "member" and not args.hub:
        p.error("--hub is required for member mode")

    dev = Device(args)
    dev.start()
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            cmd = json.loads(line)
            what = cmd.get("cmd")
            if what == "send":
                dev.send(int(cmd["seq"]), str(cmd["kind"]), int(cmd["size"]))
            elif what == "status":
                emit("status", name=dev.name, **dev.status())
            elif what == "cpu":
                emit("cpu", name=dev.name, cpu=cpu_seconds(), rss_kb=_rss_kb())
            elif what == "quit":
                break
        except Exception as exc:  # noqa: BLE001
            emit("error", where="command", error=repr(exc))
    dev.stop()
    emit("bye", name=dev.name)
    return 0


def _rss_kb() -> int:
    with open("/proc/self/status") as fh:
        for line in fh:
            if line.startswith("VmRSS:"):
                return int(line.split()[1])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
