"""Peer to peer or hub: latency, throughput and CPU in the network lab (2026-12-31).

Topologies, all with real meshcore and clipsync frames (``benchnode.py``):

``relay``       every member uses a separate hub with no key (the TV box). Two hops.
``member-hub``  one member (not the sender) is the hub for the others: today's case when the
                box is away and a laptop is elected. Two hops for the others, one for the hub.
``p2p``         full mesh: the sender sends each clip itself, directly, to every other member.

Usage (from the repo root; re-enters a rootlesskit user namespace by itself)::

    python -m tests.netlab.p2p_bench --wg /path/to/wg --out results.jsonl
    python -m tests.netlab.p2p_bench --quick --wg /path/to/wg   # functional check, seconds

Each line of ``--out`` is one clip: profile, members, topology, payload, per-receiver latency,
CPU seconds of every process for that clip, and whether every receiver got exactly the bytes
the sender sent (``identical``).
"""

from __future__ import annotations

import argparse
import json
import os
import queue
import secrets
import statistics
import subprocess
import sys
import threading
import time
from typing import Any

from tests.netlab.lab import PROFILES, Device, Lab, inlab, reexec_in_lab

PORT = 48765
TOPOLOGIES = ("relay", "member-hub", "p2p")
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class Proc:
    """A benchnode process inside a lab namespace, with its events on a queue."""

    def __init__(self, lab: Lab, dev: Device, args: list[str], python: str) -> None:
        env = dict(os.environ, PYTHONPATH=REPO, PYTHONUNBUFFERED="1")
        cmd = lab.ns_cmd(dev, python, "-m", "tests.netlab.benchnode", "--name", dev.name, *args)
        self.name = dev.name
        self.p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, text=True, cwd=REPO, env=env)
        self.events: queue.Queue[dict[str, Any]] = queue.Queue()
        self.errors: list[str] = []
        threading.Thread(target=self._read, daemon=True).start()
        threading.Thread(target=self._read_err, daemon=True).start()

    def _read(self) -> None:
        assert self.p.stdout is not None
        for line in self.p.stdout:
            try:
                self.events.put(json.loads(line))
            except json.JSONDecodeError:
                self.errors.append(line.rstrip())

    def _read_err(self) -> None:
        assert self.p.stderr is not None
        for line in self.p.stderr:
            self.errors.append(line.rstrip())

    def cmd(self, **cmd: Any) -> None:
        assert self.p.stdin is not None
        self.p.stdin.write(json.dumps(cmd) + "\n")
        self.p.stdin.flush()

    def wait_event(self, ev: str, timeout: float) -> dict[str, Any]:
        end = time.monotonic() + timeout
        while True:
            left = end - time.monotonic()
            if left <= 0:
                raise TimeoutError(f"{self.name}: no {ev} in {timeout}s; stderr: {self.errors[-5:]}")
            try:
                item = self.events.get(timeout=left)
            except queue.Empty:
                continue
            if item.get("ev") == ev:
                return item
            if item.get("ev") == "error":
                self.errors.append(json.dumps(item))
            else:
                self.stray.append(item)

    stray: list[dict[str, Any]]

    def ask(self, what: str, timeout: float = 10.0) -> dict[str, Any]:
        self.cmd(cmd=what)
        return self.wait_event(what, timeout)

    def stop(self) -> None:
        try:
            self.cmd(cmd="quit")
            self.p.wait(timeout=10)
        except Exception:  # noqa: BLE001
            self.p.kill()
            self.p.wait(timeout=5)


def start_topology(lab: Lab, topo: str, members: list[Device], box: Device | None,
                   python: str, token: str, key: str) -> tuple[dict[str, Proc], str | None]:
    """Start every process of ``topo``; return them and the hub's name (None for p2p)."""
    def url(dev: Device) -> str:
        return f"ws://{lab.ip_of(dev)}:{PORT}/"

    procs: dict[str, Proc] = {}
    common = ["--token", token, "--port", str(PORT)]
    hub_name: str | None = None
    if topo == "relay":
        assert box is not None
        hub_name = box.name
        procs[box.name] = Proc(lab, box, ["--mode", "relay", "--listen", lab.ip_of(box), *common], python)
        for m in members:
            procs[m.name] = Proc(lab, m, ["--mode", "member", "--key", key, "--hub", url(box), *common], python)
    elif topo == "member-hub":
        hub = members[-1]
        hub_name = hub.name
        procs[hub.name] = Proc(lab, hub, ["--mode", "mesh", "--key", key, "--listen", lab.ip_of(hub), *common],
                               python)
        for m in members[:-1]:
            procs[m.name] = Proc(lab, m, ["--mode", "member", "--key", key, "--hub", url(hub), *common], python)
    elif topo == "p2p":
        for m in members:
            peers = [url(o) for o in members if o is not m]
            procs[m.name] = Proc(lab, m, ["--mode", "mesh", "--key", key, "--listen", lab.ip_of(m),
                                          "--peers", *peers, *common], python)
    else:
        raise ValueError(topo)
    for p in procs.values():
        p.stray = []
    # Hubs first: a member's first connect must find its hub listening.
    for p in procs.values():
        # Up to 60 s: on a 10 Mbit/s link the previous topology's last image can still be
        # draining from the queues, and each connect attempt may wait 10 s.
        p.wait_event("ready", 90)
    expected_clients = {
        "relay": {hub_name: len(members)},
        "member-hub": {hub_name: len(members) - 1},
        "p2p": {m.name: len(members) - 1 for m in members},
    }[topo]
    end = time.monotonic() + 60
    while True:
        ok = True
        for name, p in procs.items():
            st = p.ask("status")
            if st.get("links_up") != st.get("links"):
                ok = False
            want = expected_clients.get(name)
            if want is not None and st.get("hub_state_clients") != want:
                ok = False
        if ok:
            return procs, hub_name
        if time.monotonic() > end:
            raise TimeoutError(f"{topo}: not all connected")
        time.sleep(0.2)


def one_clip(procs: dict[str, Proc], sender: str, receivers: list[str], seq: int, kind: str,
             size: int, timeout: float) -> dict[str, Any]:
    cpu0 = {n: p.ask("cpu")["cpu"] for n, p in procs.items()}
    procs[sender].cmd(cmd="send", seq=seq, kind=kind, size=size)
    sent = procs[sender].wait_event("sent", timeout)
    recvs: dict[str, dict[str, Any]] = {}
    for r in receivers:
        while True:
            ev = procs[r].wait_event("recv", timeout)
            if ev["seq"] == seq:
                recvs[r] = ev
                break
    # Let the senders' and hubs' event loops finish their writes before reading CPU.
    time.sleep(0.05)
    cpu1 = {n: p.ask("cpu")["cpu"] for n, p in procs.items()}
    lat = {r: ev["t"] - sent["t"] for r, ev in recvs.items()}
    return {
        "seq": seq,
        "frame_bytes": sent["frame_bytes"],
        "build_s": sent["t_built"] - sent["t"],
        "lat": lat,
        "lat_first": min(lat.values()),
        "lat_last": max(lat.values()),
        "identical": all(ev["frame_sha"] == sent["frame_sha"] for ev in recvs.values()),
        "dups": sum(1 for ev in recvs.values() if ev["dup"]),
        "cpu": {n: round(cpu1[n] - cpu0[n], 4) for n in procs},
    }


def run(args: argparse.Namespace) -> list[dict[str, Any]]:
    token = secrets.token_urlsafe(24)
    from cryptography.fernet import Fernet

    key = Fernet.generate_key().decode()
    payloads: list[tuple[str, str, int, int]] = []  # label, kind, size, reps
    if args.quick:
        payloads = [("text", "text", 100, 3), ("img-0.5MB", "image", 500_000, 1)]
    else:
        payloads = [("text", "text", 100, args.reps_text)]
        for mb in args.image_mb:
            payloads.append((f"img-{mb:g}MB", "image", int(mb * 1_000_000), args.reps_image))
    out: list[dict[str, Any]] = []
    sink = open(args.out, "a") if args.out else None
    seq = 0
    try:
        for prof_name in args.profiles:
            prof = PROFILES[prof_name]
            for n, topo in [(n, t) for n in args.members for t in args.topologies]:
                # A fresh lab (new namespaces) per topology: reusing one after a long image
                # run on a 10 Mbit/s link left the next topology unable to connect.
                with Lab(prof, wg_bin=args.wg) as lab:
                    box = lab.add("box", "box")
                    members = [lab.add(f"m{i}") for i in range(n)]
                    lab.finish()
                    rtt = {"m0-m1": lab.ping(members[0], members[1], 10),
                           "m0-box": lab.ping(members[0], box, 10)}
                    print(f"# {prof_name} n={n} {topo} rtt {rtt}", flush=True)
                    if True:  # one topology per lab
                        procs, hub = start_topology(lab, topo, members, box, args.python, token, key)
                        try:
                            sender = members[0].name
                            receivers = [m.name for m in members if m.name != sender]
                            if topo == "relay":
                                pass  # the box is not a receiver: it has no key
                            for label, kind, size, reps in payloads:
                                seq += 1  # warm-up clip, not recorded
                                one_clip(procs, sender, receivers, seq, kind, size, args.timeout)
                                for rep in range(reps):
                                    seq += 1
                                    res = one_clip(procs, sender, receivers, seq, kind, size, args.timeout)
                                    res.update(profile=prof_name, members=n, topology=topo, hub=hub,
                                               payload=label, size=size, rep=rep, rtt=rtt)
                                    out.append(res)
                                    if sink:
                                        sink.write(json.dumps(res) + "\n")
                                        sink.flush()
                                    time.sleep(args.gap)
                                med = statistics.median(r["lat_last"] for r in out
                                                        if r["profile"] == prof_name and r["members"] == n
                                                        and r["topology"] == topo and r["payload"] == label)
                                print(f"{prof_name:8} n={n} {topo:10} {label:10} last-receiver median "
                                      f"{med * 1000:9.1f} ms", flush=True)
                            # Every process must still be healthy and hold no frames (B81).
                            for p in procs.values():
                                st = p.ask("status")
                                if st.get("inbox_frames"):
                                    raise RuntimeError(f"{p.name} holds {st['inbox_frames']} frames")
                                if st.get("ws_extensions") and any(st["ws_extensions"]):
                                    print(f"# {p.name} negotiated {st['ws_extensions']}", flush=True)
                        finally:
                            for p in procs.values():
                                p.stop()
                            time.sleep(args.settle)  # let the link queues drain
                            errs = [e for p in procs.values() for e in p.errors if "Traceback" in e
                                    or '"error"' in e]
                            if errs:
                                print("# errors:", errs[:5], flush=True)
    finally:
        if sink:
            sink.close()
    return out


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not inlab():
        return reexec_in_lab([sys.executable, "-m", "tests.netlab.p2p_bench", *argv])
    p = argparse.ArgumentParser(description="peer to peer or hub, in the network lab")
    p.add_argument("--profiles", nargs="+", default=["lan", "tailnet"], choices=sorted(PROFILES))
    p.add_argument("--members", nargs="+", type=int, default=[2, 3, 5])
    p.add_argument("--topologies", nargs="+", default=list(TOPOLOGIES), choices=TOPOLOGIES)
    p.add_argument("--image-mb", nargs="+", type=float, default=[2.0, 5.5])
    p.add_argument("--reps-text", type=int, default=15)
    p.add_argument("--reps-image", type=int, default=4)
    p.add_argument("--gap", type=float, default=0.3)
    p.add_argument("--settle", type=float, default=5.0, help="seconds between topologies")
    p.add_argument("--timeout", type=float, default=240.0)
    p.add_argument("--wg", default=None, help="path of the wg tool (wireguard-tools)")
    p.add_argument("--python", default=sys.executable)
    p.add_argument("--out", default=None, help="append one JSON line per clip here")
    p.add_argument("--quick", action="store_true", help="tiny functional run")
    p.add_argument("--json", action="store_true", help="print all results as JSON at the end")
    args = p.parse_args(argv)
    results = run(args)
    if args.json:
        print("RESULTS " + json.dumps(results))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
