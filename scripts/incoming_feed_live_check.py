#!/usr/bin/env python3
"""Live check of the incoming feed with separate daemon processes (2026-12-31).

Starts a relay and three member daemons (``laptop`` receives; ``tablet`` and ``phone`` send),
each a real ``python -m clipsync.daemon`` process with its own config, port, state dir and
control socket, all on loopback in a sandbox directory. The members use the headless ``file``
clipboard backend (text or raw image bytes in a file), so no real clipboard is touched. The
senders reach the relay through a small TCP proxy in this script that can slow their upload
down (so a transfer takes seconds, as from a phone) and cut it.

A reader (``clipsync.incoming_reader``, the same rules as ``clipsync incoming``) follows the
laptop's feed, and each case checks what it saw:

=========  =========================================================================
one        one 2 MB image: sending, forwarding, writing, arrived; same bytes on the laptop
three      three images copied 0.4 s apart: three tiles in the sender's order
big        a 15,000,000-byte image (about 27 MB on the wire) at 4 MB/s
failed     the laptop cannot write its clipboard: ``failed`` ``write_failed`` (about 31 s)
timeout    the upload is cut and the sender kept away: ``timed_out`` ``no_frame``, then
           the sender is let back, resends, and the tile arrives ``late`` (about 50 s)
two        the tablet and the phone copy at the same time: two tiles, in order
restart    the laptop's clipsync restarts mid-transfer: the tile survives under the same
           id and arrives
=========  =========================================================================

    python3 scripts/incoming_feed_live_check.py                 # every case, about 2.5 min
    python3 scripts/incoming_feed_live_check.py --case one --case big
    python3 scripts/incoming_feed_live_check.py --keep          # keep the sandbox and logs
    python3 scripts/incoming_feed_live_check.py --serve --rate 1000000
        # no cases: keep the group up until Ctrl-C and print where things are, so a reader
        # (Win11Clip) can follow the laptop's real feed; copy on a sender by replacing its
        # clipboard file (an image's raw bytes, or text)

Exit code 0 when every case passed. Discovery is off, everything binds 127.0.0.1, image
notices are off and the D-Bus session address is removed from the children's environment,
so nothing reaches the desktop, the LAN or a daemon you are running. Stdlib only (plus the
repo's own packages).
"""

from __future__ import annotations

import argparse
import base64
import importlib.util
import os
import secrets
import shutil
import socket
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from clipsync.incoming_reader import TileBoard, watch  # noqa: E402

_spec = importlib.util.spec_from_file_location("smoke_two_processes", REPO / "scripts" / "smoke_two_processes.py")
smoke = importlib.util.module_from_spec(_spec)
assert _spec.loader is not None
_spec.loader.exec_module(smoke)

PNG = b"\x89PNG\r\n\x1a\n"
CASES = ("one", "three", "big", "failed", "timeout", "two", "restart")
STARTED = time.monotonic()


def log(message: str) -> None:
    print(f"[{time.monotonic() - STARTED:7.2f}s] {message}", flush=True)


def noise_png(size: int) -> bytes:
    return PNG + os.urandom(size - len(PNG))


# -- a throttling, cuttable TCP proxy ----------------------------------------------------


class Proxy:
    """Forwards 127.0.0.1:port to the relay. Upload (to the relay) at ``rate`` bytes/s."""

    def __init__(self, upstream_port: int) -> None:
        self.upstream_port = upstream_port
        self.rate: float | None = None
        self.refuse_until = 0.0
        self._conns: list[socket.socket] = []
        self._lock = threading.Lock()
        self._server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._server.bind(("127.0.0.1", 0))
        self._server.listen(16)
        self.port = self._server.getsockname()[1]
        self._closed = False
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self) -> None:
        while not self._closed:
            try:
                client, _ = self._server.accept()
            except OSError:
                return
            if time.monotonic() < self.refuse_until:
                client.close()
                continue
            try:
                upstream = socket.create_connection(("127.0.0.1", self.upstream_port), timeout=5)
            except OSError:
                client.close()
                continue
            upstream.settimeout(None)
            with self._lock:
                self._conns += [client, upstream]
            threading.Thread(target=self._pipe, args=(client, upstream, True), daemon=True).start()
            threading.Thread(target=self._pipe, args=(upstream, client, False), daemon=True).start()

    def _pipe(self, src: socket.socket, dst: socket.socket, throttled: bool) -> None:
        try:
            while True:
                rate = self.rate if throttled else None
                chunk = src.recv(16384 if rate else 262144)
                if not chunk:
                    break
                dst.sendall(chunk)
                if rate:
                    time.sleep(len(chunk) / rate)
        except OSError:
            pass
        finally:
            for s in (src, dst):
                try:
                    s.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                s.close()

    def cut(self, keep_away_s: float = 0.0) -> None:
        self.refuse_until = time.monotonic() + keep_away_s
        with self._lock:
            conns, self._conns = self._conns, []
        for s in conns:
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            s.close()

    def close(self) -> None:
        self._closed = True
        self.cut()
        self._server.close()


# -- the group ---------------------------------------------------------------------------


def member_toml(name: str, *, group: str, token: str, key: str, port: int, relay: int,
                clip: Path, state: Path) -> str:
    q = smoke.toml_str
    return f"""\
device_id = {q(name)}
name = {q(name.title())}
kind = {q("laptop" if name == "laptop" else name if name in ("phone", "tablet") else "other")}
group_id = {q(group)}
token = {q(token)}
e2e_key = {q(key)}
state_dir = {q(state)}
bind = "127.0.0.1"
port = {port}
discovery = false
notify_images = false
poll_interval = 0.05
reconnect_delay = 0.2
connect_timeout = 3.0
heartbeat = 5.0
missed_pongs = 4
debounce = 0.2
clipboard_backend = "file"
clipboard_file = {q(clip)}

[relay]
address = {q(f"127.0.0.1:{relay}")}
device_id = "smoke-relay"
"""


@dataclass
class Member:
    name: str
    config: Path
    clip: Path
    sock: Path
    proxy: Proxy | None = None
    child: object | None = None


@dataclass
class Live:
    work: Path
    env: dict[str, str]
    relay: object
    members: dict[str, Member]
    proxies: list[Proxy] = field(default_factory=list)

    def start(self, name: str) -> None:
        m = self.members[name]
        m.child = smoke.start_child(name, m.config, self.work / "logs", self.env)
        # start_child gives each child its own control socket there.
        m.sock = self.work / "logs" / f"{name}.sock"

    def stop(self, name: str) -> None:
        m = self.members[name]
        if m.child is not None:
            smoke.stop_child(m.child)
            m.child = None

    def close(self) -> None:
        for name in list(self.members):
            self.stop(name)
        smoke.stop_child(self.relay)
        for p in self.proxies:
            p.close()


def build(work: Path) -> Live:
    (work / "logs").mkdir(parents=True, exist_ok=True)
    env = smoke.child_env(work)
    env.pop("DBUS_SESSION_BUS_ADDRESS", None)
    env["XDG_RUNTIME_DIR"] = str(work / "runtime")
    (work / "runtime").mkdir(mode=0o700, exist_ok=True)
    group = "incoming-live-" + secrets.token_hex(3)
    token = secrets.token_urlsafe(24)
    key = base64.urlsafe_b64encode(os.urandom(32)).decode()
    relay_port = smoke.free_port()
    relay_cfg = work / "relay.toml"
    relay_cfg.write_text(smoke.relay_toml(group, token, relay_port, work / "state" / "relay"))
    relay = smoke.start_child("relay", relay_cfg, work / "logs", env)
    live = Live(work=work, env=env, relay=relay, members={})
    for name in ("laptop", "tablet", "phone"):
        proxy = None
        target = relay_port
        if name != "laptop":
            proxy = Proxy(relay_port)
            live.proxies.append(proxy)
            target = proxy.port
        clip = work / "clips" / name / "clipboard"
        clip.parent.mkdir(parents=True, exist_ok=True)
        cfg = work / f"{name}.toml"
        cfg.write_text(member_toml(name, group=group, token=token, key=key, port=smoke.free_port(),
                                   relay=target, clip=clip, state=work / "state" / name))
        live.members[name] = Member(name, cfg, clip, work / "logs" / f"{name}.sock", proxy)
        live.start(name)
    return live


# -- the reader --------------------------------------------------------------------------


class Reader:
    """Follows the laptop's feed in a thread, with the reference reader's rules."""

    def __init__(self, sock: Path) -> None:
        self.board: TileBoard | None = None
        self.notes: list[str] = []
        self.firsts: dict[str, float] = {}
        self.reasons: dict[str, list[tuple[str, str | None]]] = {}
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._thread = threading.Thread(target=lambda: watch(sock, self._on, stop=self._stop.is_set), daemon=True)
        self._thread.start()

    def _on(self, board: TileBoard, changes, note) -> None:
        with self._lock:
            self.board = board
            if note:
                self.notes.append(note)
            for _what, tile in changes:
                self.firsts.setdefault(tile.id, time.monotonic())
                self.reasons.setdefault(tile.id, []).append((tile.state, tile.reason))

    def tiles(self) -> dict:
        with self._lock:
            if self.board is None:
                return {}
            return {k: (t.state, list(t.history), t) for k, t in self.board.tiles.items()}

    def wait(self, done, timeout: float, what: str) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if done(self.tiles()):
                return True
            time.sleep(0.05)
        log(f"  waited {timeout:.0f} s for {what}: no")
        return False

    def stop(self) -> None:
        self._stop.set()


def new_tiles(reader: Reader, before: set[str], sender: str | None = None) -> list:
    out = [t for k, (_s, _h, t) in reader.tiles().items() if k not in before and (sender is None or t.sender == sender)]
    return sorted(out, key=lambda t: t.sort_key)


def copy(live: Live, name: str, data: bytes) -> float:
    clip = live.members[name].clip
    tmp = clip.with_name(".copy.tmp")
    tmp.write_bytes(data)
    os.replace(tmp, clip)
    return time.monotonic()


# -- the cases ---------------------------------------------------------------------------


def case_one(live: Live, reader: Reader) -> list[str]:
    before = set(reader.tiles())
    live.members["tablet"].proxy.rate = 4_000_000
    data = noise_png(2_000_000)
    t0 = copy(live, "tablet", data)
    ok = reader.wait(lambda ts: any(t.state in ("arrived", "failed") for t in new_tiles(reader, before)), 30, "the image")
    tiles = new_tiles(reader, before)
    errors = []
    if not ok or len(tiles) != 1:
        return [f"expected one tile, got {[(t.id, t.history) for t in tiles]}"]
    tile = tiles[0]
    if tile.history != ["sending", "forwarding", "writing", "arrived"]:
        errors.append(f"states {tile.history}")
    if live.members["laptop"].clip.read_bytes() != data:
        errors.append("the laptop's clipboard does not hold the same bytes")
    log(f"  one: first event {reader.firsts[tile.id] - t0:.2f} s after the copy, {tile.wire_bytes} bytes on the wire")
    return errors


def case_three(live: Live, reader: Reader) -> list[str]:
    before = set(reader.tiles())
    live.members["tablet"].proxy.rate = 4_000_000
    for size in (3_000_000, 500_000, 1_500_000):
        copy(live, "tablet", noise_png(size))
        time.sleep(0.4)
    reader.wait(lambda ts: len(new_tiles(reader, before)) >= 3 and all(not t.waiting for t in new_tiles(reader, before)), 45, "three tiles")
    tiles = new_tiles(reader, before)
    errors = []
    if len(tiles) != 3:
        errors.append(f"expected 3 tiles, got {len(tiles)}: {[(t.id, t.history) for t in tiles]}")
    orders = [t.order for t in tiles]
    if orders != sorted(orders) or len(set(orders)) != len(orders):
        errors.append(f"order {orders}")
    if tiles and tiles[-1].state != "arrived":
        errors.append(f"the last copy ended {tiles[-1].state} {tiles[-1].reason}")
    for t in tiles:
        if t.state not in ("arrived", "failed") or (t.state == "failed" and t.reason != "superseded"):
            errors.append(f"{t.id} ended {t.state} {t.reason}")
    log(f"  three: {[(t.order, t.state, t.reason) for t in tiles]}")
    return errors


def case_big(live: Live, reader: Reader) -> list[str]:
    before = set(reader.tiles())
    live.members["tablet"].proxy.rate = 4_000_000
    data = noise_png(15_000_000)
    t0 = copy(live, "tablet", data)
    reader.wait(lambda ts: any(not t.waiting for t in new_tiles(reader, before)), 90, "the big image")
    t1 = time.monotonic()
    tiles = new_tiles(reader, before)
    if len(tiles) != 1:
        return [f"expected one tile, got {[(t.id, t.history) for t in tiles]}"]
    tile, errors = tiles[0], []
    if tile.history != ["sending", "forwarding", "writing", "arrived"]:
        errors.append(f"states {tile.history}")
    if not tile.wire_bytes or tile.wire_bytes < 25_000_000:
        errors.append(f"wire_bytes {tile.wire_bytes}")
    if tile.size != len(data) or live.members["laptop"].clip.read_bytes() != data:
        errors.append("the laptop's clipboard does not hold the same bytes")
    log(f"  big: tile {reader.firsts[tile.id] - t0:.2f} s after the copy, arrived after {t1 - t0:.1f} s, "
        f"{tile.wire_bytes / 1e6:.1f} MB on the wire")
    return errors


def case_failed(live: Live, reader: Reader) -> list[str]:
    before = set(reader.tiles())
    folder = live.members["laptop"].clip.parent
    folder.chmod(0o500)  # the laptop can no longer write its clipboard file
    try:
        live.members["phone"].proxy.rate = None
        copy(live, "phone", noise_png(300_000))
        reader.wait(lambda ts: any(not t.waiting for t in new_tiles(reader, before)), 60, "the failure")
    finally:
        folder.chmod(0o700)
    tiles = new_tiles(reader, before)
    if len(tiles) != 1:
        return [f"expected one tile, got {[(t.id, t.history) for t in tiles]}"]
    tile = tiles[0]
    log(f"  failed: {tile.history} {tile.reason}")
    if tile.state != "failed" or tile.reason != "write_failed":
        return [f"ended {tile.state} {tile.reason}"]
    return []


def case_timeout(live: Live, reader: Reader) -> list[str]:
    before = set(reader.tiles())
    proxy = live.members["phone"].proxy
    proxy.rate = 100_000  # 0.1 MB/s: the upload takes about 18 s
    copy(live, "phone", noise_png(1_000_000))
    if not reader.wait(lambda ts: any(t.state == "sending" for t in new_tiles(reader, before)), 20, "sending"):
        return ["no sending entry"]
    tile = new_tiles(reader, before)[0]
    deadline_s = 30 + 8 * (tile.wire_bytes or 0) / 1e6
    proxy.cut(keep_away_s=deadline_s + 8)  # the frame never gets there in time
    log(f"  timeout: upload cut, phone kept away {deadline_s + 8:.0f} s (feed deadline {deadline_s:.0f} s)")
    reader.wait(lambda ts: ts.get(tile.id, ("",))[0] == "timed_out", deadline_s + 6, "timed_out")
    proxy.rate = None
    reader.wait(lambda ts: ts.get(tile.id, ("",))[0] == "arrived", 60, "the late arrival")
    state, history, final = reader.tiles()[tile.id]
    reasons = [r for st, r in reader.reasons.get(tile.id, []) if st == "timed_out"]
    log(f"  timeout: {history}, timed out with {reasons}, late {final.late}")
    errors = []
    if reasons != ["no_frame"]:
        errors.append(f"timed out {reasons} (states {history})")
    if state != "arrived" or not final.late:
        errors.append(f"ended {state}, late {final.late}")
    return errors


def case_two(live: Live, reader: Reader) -> list[str]:
    before = set(reader.tiles())
    live.members["tablet"].proxy.rate = 2_000_000
    live.members["phone"].proxy.rate = 2_000_000
    sent = {"tablet": noise_png(3_000_000), "phone": noise_png(1_000_000)}
    copy(live, "tablet", sent["tablet"])
    time.sleep(0.15)
    copy(live, "phone", sent["phone"])
    reader.wait(lambda ts: len(new_tiles(reader, before)) >= 2 and all(not t.waiting for t in new_tiles(reader, before)), 45, "two tiles")
    tiles = new_tiles(reader, before)  # in the order a reader shows them
    log(f"  two: {[(t.sender, t.order, t.history, t.reason) for t in tiles]}")
    errors = []
    if sorted(t.sender for t in tiles) != ["phone", "tablet"]:
        return [f"tiles {[(t.sender, t.id) for t in tiles]}"]
    # The order is each sender's clock when its daemon read the copy (under load the phone's
    # can come first). Last writer wins: the newer clip arrives and stays on the clipboard;
    # the older one either arrived before it or ended superseded.
    older, newer = tiles
    if newer.state != "arrived":
        errors.append(f"the newer clip ({newer.sender}) ended {newer.state} {newer.reason}")
    if not (older.state == "arrived" or (older.state == "failed" and older.reason == "superseded")):
        errors.append(f"the older clip ({older.sender}) ended {older.state} {older.reason}")
    if live.members["laptop"].clip.read_bytes() != sent[newer.sender]:
        errors.append("the laptop's clipboard does not hold the newer clip")
    return errors


def case_restart(live: Live, reader: Reader) -> list[str]:
    before = set(reader.tiles())
    live.members["tablet"].proxy.rate = 1_500_000
    data = noise_png(8_000_000)  # about 14 MB on the wire, about 9 s at 1.5 MB/s
    copy(live, "tablet", data)
    if not reader.wait(lambda ts: any(t.state == "sending" for t in new_tiles(reader, before)), 20, "sending"):
        return ["no sending entry"]
    tile = new_tiles(reader, before, "tablet")[0]
    session = reader.board.session if reader.board else None
    log("  restart: stopping the laptop's clipsync mid-transfer")
    live.stop("laptop")
    time.sleep(1.0)
    live.start("laptop")
    reader.wait(lambda ts: ts.get(tile.id, ("",))[0] in ("arrived", "failed"), 60, "the image after the restart")
    state, history, final = reader.tiles()[tile.id]
    new_session = reader.board.session if reader.board else None
    log(f"  restart: {history}, session {session} -> {new_session}, notes {reader.notes[-3:]}")
    errors = []
    if new_session == session:
        errors.append("the session did not change")
    if state != "arrived":
        errors.append(f"ended {state} {final.reason}")
    if live.members["laptop"].clip.read_bytes() != data:
        errors.append("the laptop's clipboard does not hold the same bytes")
    return errors


def settle(live: Live, timeout: float = 20.0) -> bool:
    """Wait until every member's clipboard holds the same clip.

    A copy made on a member while a clip from another member is still being written there
    is lost (B86: the write lands before the poll reads the copy), so each case copies only
    once the group is quiet.
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            held = {m.clip.read_bytes() for m in live.members.values()}
        except OSError:
            held = set()
        if len(held) == 1:
            return True
        time.sleep(0.05)
    return False


def wait_ready(live: Live, reader: Reader) -> bool:
    """Every member's feed answers, and a small text reaches the laptop from both senders."""
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline and reader.board is None:
        time.sleep(0.1)
    if reader.board is None:
        return False
    for name in ("tablet", "phone"):
        text = f"ready from {name} {secrets.token_hex(4)}"
        copy(live, name, text.encode())
        end = time.monotonic() + 30
        while time.monotonic() < end:
            if smoke.read_text(live.members["laptop"].clip) == text:
                break
            time.sleep(0.05)
        else:
            return False
        if not settle(live):
            return False
    time.sleep(1.0)  # let the coming_sub / coming_ready exchange of every link settle
    return True


def serve(live: Live, seconds: float, rate: float | None) -> int:
    for m in live.members.values():
        if m.proxy is not None:
            m.proxy.rate = rate
    print(f"laptop feed:  CLIPSYNC_CONTROL_SOCKET={live.members['laptop'].sock}", flush=True)
    print(f"  watch it:   python3 -m clipsync.cli incoming --socket {live.members['laptop'].sock}", flush=True)
    for name in ("tablet", "phone"):
        print(f"{name} copies: replace {live.members[name].clip} (cp image.png there)", flush=True)
    print(f"laptop clipboard file: {live.members['laptop'].clip}", flush=True)
    print(f"senders' upload: {'not slowed' if not rate else f'{rate:.0f} bytes/s'}; Ctrl-C to stop", flush=True)
    end = time.monotonic() + seconds if seconds > 0 else None
    try:
        while end is None or time.monotonic() < end:
            time.sleep(0.2)
    except KeyboardInterrupt:
        pass
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--case", action="append", choices=CASES, help="run only these (repeat)")
    parser.add_argument("--workdir", help="sandbox directory to use (default: a new temp dir)")
    parser.add_argument("--keep", action="store_true", help="keep the sandbox and the logs")
    parser.add_argument("--serve", action="store_true",
                        help="run no case: keep the group up until Ctrl-C (or --serve-seconds)")
    parser.add_argument("--serve-seconds", type=float, default=0.0, help="with --serve: stop after this long")
    parser.add_argument("--rate", type=float, default=0.0,
                        help="with --serve: the senders' upload speed in bytes/s (default: not slowed)")
    args = parser.parse_args(argv)
    cases = args.case or list(CASES)
    work = Path(args.workdir) if args.workdir else Path(tempfile.mkdtemp(prefix="clipsync-incoming-live-"))
    work.mkdir(parents=True, exist_ok=True)
    log(f"sandbox {work}")
    live = build(work)
    reader = Reader(live.members["laptop"].sock)
    results: dict[str, list[str]] = {}
    try:
        if not wait_ready(live, reader):
            print("FAIL: the group did not come up", flush=True)
            for name, m in live.members.items():
                print(f"--- {name}\n{m.child.tail(40) if m.child else ''}")
            return 1
        log("group up: relay, laptop, tablet, phone")
        if args.serve:
            return serve(live, args.serve_seconds, args.rate or None)
        for case in cases:
            if not settle(live):
                log("  the group's clipboards did not settle before the case")
            log(f"case {case}")
            started = time.monotonic()
            try:
                errors = globals()[f"case_{case}"](live, reader)
            except Exception as exc:  # noqa: BLE001 - report and go on with the next case
                errors = [f"{type(exc).__name__}: {exc}"]
            results[case] = errors
            log(f"case {case}: {'PASS' if not errors else 'FAIL ' + '; '.join(errors)} ({time.monotonic() - started:.1f} s)")
            time.sleep(0.5)
    finally:
        reader.stop()
        live.close()
        if not args.keep and not args.workdir:
            shutil.rmtree(work, ignore_errors=True)
    passed = sum(1 for e in results.values() if not e)
    print(f"{'PASS' if passed == len(results) else 'FAIL'}: {passed} of {len(results)} cases "
          f"({time.monotonic() - STARTED:.1f} s)", flush=True)
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
