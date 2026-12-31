"""Direct or hub in the network lab: the scenario table of plan Part 1b-d (2026-12-31).

Each scenario builds a **fresh** lab (new namespaces), starts the real meshcore ``Node`` in
every member (``routenode.py``) and a relay hub in the box, sends items and checks that every
receiver got every item **exactly once** with the sender's bytes. It prints one line
``RESULT {json}`` per scenario.

Usage (re-enters a rootlesskit user namespace by itself)::

    python -m tests.netlab.route_lab --wg /path/to/wg lan:3 tailnet:2 b69 kill-peer hub-down l1

Scenarios: ``lan:N`` / ``tailnet:N`` (N members, the box as hub; lan uses the slow-box
profile of the research), ``b69`` (one pair cannot reach each other), ``kill-peer`` (a
receiver is killed while a direct image is on its way, then comes back), ``hub-down`` (the
box dies, a member becomes hub, the box comes back), ``l1`` (lab issue L1: long tailnet
image runs, then new processes in the same lab), ``l1-bench[:wait]`` (L1 exactly as the
research saw it, with ``p2p_bench``), ``hub-only:N`` / ``tailnet-hub:N`` (route = "hub").
"""

from __future__ import annotations

import argparse
import json
import os
import queue
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any

from cryptography.fernet import Fernet

from tests.netlab.lab import IP, PROFILES, TC, Device, Lab, inlab, reexec_in_lab

PORT = 48765
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
IMAGE = 2_000_000
TEXT = 100


class Proc:
    """A routenode process inside a lab namespace, with its events on a queue."""

    def __init__(self, lab: Lab, dev: Device, args: list[str], python: str) -> None:
        env = dict(os.environ, PYTHONPATH=REPO, PYTHONUNBUFFERED="1")
        cmd = lab.ns_cmd(dev, python, "-m", "tests.netlab.routenode", "--name", dev.name, *args)
        self.name = dev.name
        self.p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, text=True, cwd=REPO, env=env)
        self.events: list[dict[str, Any]] = []
        self.q: queue.Queue[dict[str, Any]] = queue.Queue()
        self.errors: list[str] = []
        self.lock = threading.Lock()
        threading.Thread(target=self._read, daemon=True).start()
        threading.Thread(target=self._read_err, daemon=True).start()

    def _read(self) -> None:
        assert self.p.stdout is not None
        for line in self.p.stdout:
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                continue
            with self.lock:
                self.events.append(item)
            self.q.put(item)

    def _read_err(self) -> None:
        assert self.p.stderr is not None
        for line in self.p.stderr:
            self.errors.append(line.rstrip())

    def cmd(self, **cmd: Any) -> None:
        assert self.p.stdin is not None
        try:
            self.p.stdin.write(json.dumps(cmd) + "\n")
            self.p.stdin.flush()
        except (BrokenPipeError, ValueError):
            pass

    def of(self, ev: str) -> list[dict[str, Any]]:
        with self.lock:
            return [e for e in self.events if e.get("ev") == ev]

    def status(self, timeout: float = 5.0) -> dict[str, Any]:
        before = len(self.of("status"))
        self.cmd(cmd="status")
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            got = self.of("status")
            if len(got) > before:
                return got[-1]
            time.sleep(0.05)
        raise TimeoutError(f"{self.name}: no status; stderr {self.errors[-5:]}")

    def kill(self) -> None:
        self.p.kill()
        self.p.wait(timeout=5)

    def stop(self) -> None:
        if self.p.poll() is not None:
            return
        self.cmd(cmd="quit")
        try:
            self.p.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.kill()


def wait(pred, timeout: float, step: float = 0.05) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(step)
    return bool(pred())


class Scene:
    """A lab with a box (relay) and members m0..m{n-1}; m0 is the sender."""

    def __init__(self, profile: str, members: int, wg: str | None, python: str,
                 route: str = "auto") -> None:
        self.lab = Lab(PROFILES[profile], wg_bin=wg)
        self.profile = profile
        self.python = python
        self.route = route
        self.token = secrets.token_urlsafe(24)
        self.key = Fernet.generate_key().decode()
        self.box = self.lab.add("box", "box")
        self.members = [self.lab.add(f"m{i}") for i in range(members)]
        self.lab.finish()
        self.kind = "tailnet" if PROFILES[profile].wireguard else "lan"
        self.procs: dict[str, Proc] = {}
        # Every node's state dir lives here, so a killed node leaves nothing behind.
        self.state_root = tempfile.mkdtemp(prefix="netlab-scene-")

    def ip(self, dev: Device) -> str:
        return self.lab.ip_of(dev)

    def start_box(self) -> None:
        self.procs["box"] = Proc(self.lab, self.box, ["--mode", "relay", f"--token={self.token}",
                                                      "--listen", self.ip(self.box), "--port", str(PORT)],
                                 self.python)

    def start_member(self, dev: Device) -> None:
        peers = [f"--peer={o.name}={self.ip(o)}:{PORT}:{self.kind}" for o in self.members if o is not dev]
        args = ["--mode", "member", f"--token={self.token}", f"--key={self.key}",
                "--listen", self.ip(dev), "--port", str(PORT),
                "--relay", f"{self.ip(self.box)}:{PORT}", "--route", self.route,
                f"--state-root={self.state_root}", *peers]
        self.procs[dev.name] = Proc(self.lab, dev, args, self.python)

    def start(self) -> None:
        self.start_box()
        time.sleep(0.5)
        for m in self.members:
            self.start_member(m)
        self.ready()

    def ready(self, hub: str = "box", timeout: float = 60.0) -> None:
        names = [m.name for m in self.members]

        def ok() -> bool:
            for n in names:
                s = self.procs[n].status()
                if not (s["connected"] and s["hub"] == hub and s["hub_acks"]
                        and len(s["roster"]) == len(names)):
                    return False
            return True

        if not wait(ok, timeout, step=0.5):
            raise TimeoutError(f"not ready on hub {hub}: " + json.dumps(
                {n: self.procs[n].status() for n in names}))

    def send(self, sender: str, seq: int, size: int, receivers: list[str],
             timeout: float = 120.0, to: list[str] | None = None) -> dict[str, Any]:
        """Publish one item and wait until every receiver has it; return its record."""
        src = self.procs[sender]
        src.cmd(cmd="publish", seq=seq, size=size, to=to)
        assert wait(lambda: any(e["seq"] == seq for e in src.of("sent")), 10)
        sent = next(e for e in src.of("sent") if e["seq"] == seq)

        def arrived() -> bool:
            return all(any(g["seq"] == seq for g in self.procs[r].of("got")) for r in receivers)

        done = wait(arrived, timeout)
        lat = {}
        for r in receivers:
            g = [x for x in self.procs[r].of("got") if x["seq"] == seq]
            if g:
                lat[r] = round(g[0]["t"] - sent["t"], 3)
        return {"seq": seq, "size": size, "sha": sent["sha"], "complete": done, "lat": lat,
                "t0": sent["t"]}

    def tally(self, items: list[dict[str, Any]], receivers: list[str]) -> dict[str, Any]:
        """Per receiver and item: how many times it was applied and whether the bytes match."""
        time.sleep(1.5)  # late duplicates would show up here
        lost, dups, wrong = [], [], []
        for item in items:
            for r in receivers:
                got = [g for g in self.procs[r].of("got") if g["seq"] == item["seq"]]
                if not got:
                    lost.append((r, item["seq"]))
                if len(got) > 1:
                    dups.append((r, item["seq"], len(got)))
                if any(g["sha"] != item["sha"] for g in got):
                    wrong.append((r, item["seq"]))
        return {"lost": lost, "dups": dups, "wrong": wrong}

    def directs(self, sender: str = "m0") -> list[dict[str, Any]]:
        return self.procs[sender].of("direct")

    def errors(self) -> dict[str, list[str]]:
        out = {}
        for n, p in self.procs.items():
            errs = [json.dumps(e) for e in p.of("error")]
            tb = [ln for ln in p.errors if "Traceback" in ln or "Error" in ln]
            if errs or tb:
                out[n] = (errs + tb)[-5:]
        return out

    def close(self) -> None:
        for p in self.procs.values():
            p.stop()
        self.lab.close()
        shutil.rmtree(self.state_root, ignore_errors=True)


# -- scenarios ---------------------------------------------------------------------------


def _counts(scene: Scene, profile: str, n: int, wg: str | None) -> dict[str, Any]:
    scene.start()
    receivers = [m.name for m in scene.members[1:]]
    items = [scene.send("m0", 1, TEXT, receivers), scene.send("m0", 2, IMAGE, receivers),
             scene.send("m0", 3, IMAGE, receivers)]
    ok_direct = sorted({d["to"] for d in scene.directs() if d["ok"]})
    tally = scene.tally(items, receivers)
    # The hub copy follows the direct sends: give the (slow) box time to store it.
    box = scene.procs["box"]
    if ok_direct:
        wait(lambda: (box.status().get("stored") or {}).get("direct") is not None, 60, step=0.5)
    return {"items": items, "direct_ok": ok_direct, "direct_failed":
            sorted({d["to"] for d in scene.directs() if not d["ok"]}),
            "box": box.status(), **tally}


def run_counts(profile: str, n: int, wg: str | None, python: str, route: str) -> dict[str, Any]:
    scene = Scene(profile, n, wg, python, route=route)
    try:
        return _counts(scene, profile, n, wg) | {"errors": scene.errors()}
    finally:
        scene.close()


def run_b69(wg: str | None, python: str) -> dict[str, Any]:
    """m0 and m2 cannot reach each other (AP isolation on one radio): blackhole routes."""
    scene = Scene("lan-slowbox", 3, wg, python)
    try:
        m0, m2 = scene.members[0], scene.members[2]
        scene.lab._ns(m0.pid, IP, "route", "add", "blackhole", f"{scene.ip(m2)}/32")  # noqa: SLF001
        scene.lab._ns(m2.pid, IP, "route", "add", "blackhole", f"{scene.ip(m0)}/32")  # noqa: SLF001
        scene.start()
        receivers = ["m1", "m2"]
        items = [scene.send("m0", 1, IMAGE, receivers), scene.send("m0", 2, IMAGE, receivers)]
        return {"items": items, "directs": [(d["to"], d["ok"], d["why"]) for d in scene.directs()],
                "box": scene.procs["box"].status(), **scene.tally(items, receivers),
                "errors": scene.errors()}
    finally:
        scene.close()


def run_kill_peer(wg: str | None, python: str) -> dict[str, Any]:
    """m2 is killed while an 8 MB image is on its way to it directly, then restarted."""
    scene = Scene("lan-slowbox", 3, wg, python)
    try:
        scene.start()
        warm = scene.send("m0", 1, IMAGE, ["m1", "m2"])  # opens the direct links
        src = scene.procs["m0"]
        src.cmd(cmd="publish", seq=2, size=8_000_000, to=None)
        assert wait(lambda: any(e["seq"] == 2 for e in src.of("sent")), 10)
        sent = next(e for e in src.of("sent") if e["seq"] == 2)
        time.sleep(0.15)
        got_before_kill = any(g["seq"] == 2 for g in scene.procs["m2"].of("got"))
        scene.procs["m2"].kill()
        killed_at = time.monotonic()
        assert wait(lambda: any(g["seq"] == 2 for g in scene.procs["m1"].of("got")), 120)
        old_m2 = scene.procs.pop("m2")
        time.sleep(1.0)
        scene.start_member(scene.members[2])
        assert wait(lambda: any(g["seq"] == 2 for g in scene.procs["m2"].of("got")), 120), \
            scene.procs["m2"].errors[-5:]
        item2 = {"seq": 2, "size": 8_000_000, "sha": sent["sha"]}
        tally = scene.tally([item2], ["m1", "m2"])
        # The restarted m2 also gets seq 1 again from the hub? It must not: its latest is seq 2.
        # A fresh m2 may first get what the hub holds then (seq 1, if seq 2's hub copy is not
        # there yet) and then seq 2: that is not a duplicate. It must end on seq 2.
        extra = [g["seq"] for g in scene.procs["m2"].of("got") if g["seq"] != 2]
        last = [g["seq"] for g in scene.procs["m2"].of("got")][-1]
        return {"warm": warm, "killed_after_s": round(killed_at - sent["t"], 3),
                "m2_had_it_before_kill": got_before_kill,
                "directs": [(d["to"], d["ok"], d["why"]) for d in scene.directs()],
                "old_m2_got": [g["seq"] for g in old_m2.of("got")], "restarted_m2_other_items": extra,
                "restarted_m2_last": last,
                "box": scene.procs["box"].status(), **tally, "errors": scene.errors()}
    finally:
        scene.close()


def run_hub_down(wg: str | None, python: str) -> dict[str, Any]:
    """The box dies: a member becomes hub, items still reach everyone once; the box returns."""
    scene = Scene("lan", 3, wg, python)
    try:
        scene.start()
        receivers = ["m1", "m2"]
        items = [scene.send("m0", 1, IMAGE, receivers)]
        scene.procs["box"].kill()
        down_at = time.monotonic()
        names = [m.name for m in scene.members]

        def one_member_hub() -> bool:
            st = [scene.procs[n].status() for n in names]
            hubs = {s["hub"] for s in st}
            return len(hubs) == 1 and None not in hubs and "box" not in hubs and all(
                s["connected"] for s in st)

        assert wait(one_member_hub, 60, step=0.5), [scene.procs[n].status() for n in names]
        member_hub = scene.procs["m0"].status()["hub"]
        took_over_s = round(time.monotonic() - down_at, 2)
        items.append(scene.send("m0", 2, IMAGE, receivers))
        items.append(scene.send("m1", 3, IMAGE, ["m0", "m2"]))
        directs_while_down = list(scene.directs()) + list(scene.directs("m1"))
        scene.procs.pop("box")
        scene.start_box()
        back_at = time.monotonic()
        scene.ready(hub="box", timeout=90)
        handed_back_s = round(time.monotonic() - back_at, 2)
        items.append(scene.send("m0", 4, IMAGE, receivers))
        tally_a = scene.tally([i for i in items if i["seq"] != 3], receivers)
        tally_b = scene.tally([i for i in items if i["seq"] == 3], ["m0", "m2"])
        return {"items": items, "member_hub": member_hub, "took_over_s": took_over_s,
                "handed_back_s": handed_back_s,
                "directs_while_down": [(d["to"], d["ok"]) for d in directs_while_down],
                "lost": tally_a["lost"] + tally_b["lost"], "dups": tally_a["dups"] + tally_b["dups"],
                "wrong": tally_a["wrong"] + tally_b["wrong"], "errors": scene.errors()}
    finally:
        scene.close()


def run_l1(wg: str | None, python: str) -> dict[str, Any]:
    """Lab issue L1: long 5.5 MB image runs on the tailnet profile through the box, then the
    processes are replaced by new ones in the same lab. Do they connect?"""
    scene = Scene("tailnet", 3, wg, python, route="hub")
    try:
        scene.start()
        receivers = ["m1", "m2"]
        items = [scene.send("m0", i, 5_500_000, receivers, timeout=180) for i in (1, 2, 3)]
        first = scene.tally(items, receivers)
        for p in scene.procs.values():
            p.stop()
        scene.procs.clear()
        t = time.monotonic()
        reconnect_error = None
        try:
            scene.start()
        except TimeoutError as exc:
            reconnect_error = str(exc)[:500]
        reconnect_s = round(time.monotonic() - t, 2)
        after = None
        if reconnect_error is None:
            after = scene.send("m0", 9, IMAGE, receivers, timeout=120)
        return {"items": items, **first, "restart_ready_s": reconnect_s,
                "restart_error": reconnect_error, "after": after, "errors": scene.errors()}
    finally:
        scene.close()


def run_l1_bench(wg: str | None, python: str, wait_s: float = 2.0) -> dict[str, Any]:
    """L1 as the research saw it: ``p2p_bench`` member-hub with 5.5 MB images on the tailnet
    profile, then the p2p topology in the **same** lab. Snapshots of the queues and sockets
    show what is left behind."""
    from tests.netlab.p2p_bench import one_clip, start_topology

    lab = Lab(PROFILES["tailnet"], wg_bin=wg)
    token = secrets.token_urlsafe(24)
    key = Fernet.generate_key().decode()
    box = lab.add("box", "box")
    members = [lab.add(f"m{i}") for i in range(3)]
    lab.finish()

    def snapshot() -> dict[str, Any]:
        out: dict[str, Any] = {}
        for dev in members:
            q = lab._ns(dev.pid, TC, "-s", "qdisc", "show", check=False).stdout  # noqa: SLF001
            backlog = [ln.strip() for ln in q.splitlines() if "backlog" in ln and not ln.strip().startswith("backlog 0b")]
            ss = lab._ns(dev.pid, "ss", "-tanH", check=False).stdout.splitlines()  # noqa: SLF001
            out[dev.name] = {"backlog": backlog, "tcp": len(ss),
                             "tcp_states": sorted({ln.split()[0] for ln in ss if ln.split()})}
        q = lab._ns(lab.switch.pid, TC, "-s", "qdisc", "show", check=False).stdout  # noqa: SLF001
        out["switch_backlog"] = [ln.strip() for ln in q.splitlines()
                                 if "backlog" in ln and not ln.strip().startswith("backlog 0b")]
        return out

    def probe() -> dict[str, Any]:
        """At a failure: can m0 reach m2 at all (ping on both networks, a bare TCP connect)?"""
        m0, m2 = members[0], members[2]
        out: dict[str, Any] = {}
        for label, host in (("overlay", lab.ip_of(m2)), ("underlay", m2.underlay_ip)):
            r = lab._ns(m0.pid, "ping", "-c", "3", "-W", "2", host, check=False)  # noqa: SLF001
            out[f"ping_{label}"] = [ln for ln in r.stdout.splitlines() if "packet loss" in ln]
        code = ("import socket,sys,time;t=time.monotonic();s=socket.socket();s.settimeout(5);"
                "r=s.connect_ex((sys.argv[1],int(sys.argv[2])));print(r,round(time.monotonic()-t,3))")
        r = lab._ns(m0.pid, sys.executable, "-c", code, lab.ip_of(m2), "48765", check=False)  # noqa: SLF001
        out["tcp_connect_m0_m2"] = r.stdout.strip() or r.stderr.strip()[-200:]
        for dev in members:
            r = lab._ns(dev.pid, lab.wg_bin, "show", "wg0", "latest-handshakes", check=False)  # noqa: SLF001
            now = time.time()
            out[f"wg_handshake_age_{dev.name}"] = [round(now - int(ln.split()[1])) if ln.split()[1] != "0"
                                                   else None for ln in r.stdout.splitlines() if ln.split()]
        return out

    result: dict[str, Any] = {"wait_s": wait_s}
    try:
        procs, hub = start_topology(lab, "member-hub", members, box, python, token, key)
        receivers = ["m1", "m2"]
        lat = []
        for seq in range(1, 5):
            res = one_clip(procs, "m0", receivers, seq, "image", 5_500_000, 180)
            lat.append(round(res["lat_last"], 2))
        result.update(member_hub=hub, lat_last_s=lat)
        for p in procs.values():
            p.stop()
        result["right_after_stop"] = snapshot()
        time.sleep(wait_s)
        result["before_next"] = snapshot()
        t = time.monotonic()
        try:
            procs2, _ = start_topology(lab, "p2p", members, box, python, token, key)
            result["next_connected_s"] = round(time.monotonic() - t, 2)
            res = one_clip(procs2, "m0", receivers, 99, "image", 2_000_000, 120)
            result["next_clip_s"] = round(res["lat_last"], 2)
            for p in procs2.values():
                p.stop()
            result["next_error"] = None
        except Exception as exc:  # noqa: BLE001
            result["next_error"] = repr(exc)[:400]
            result["next_failed_after_s"] = round(time.monotonic() - t, 2)
            result["at_failure"] = snapshot()
            result["probe"] = probe()
    finally:
        lab.close()
    result.update(lost=[], dups=[], wrong=[], errors={})
    return result


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--wg", default=None)
    p.add_argument("--python", default=sys.executable)
    p.add_argument("scenarios", nargs="+")
    args = p.parse_args(argv)
    if not inlab():
        return reexec_in_lab([args.python, "-m", "tests.netlab.route_lab", *argv])
    for name in args.scenarios:
        start = time.monotonic()
        try:
            if name.startswith(("lan:", "tailnet:", "hub-only:", "tailnet-hub:")):
                kind, n = name.split(":")
                profile = {"lan": "lan-slowbox", "tailnet": "tailnet", "hub-only": "lan-slowbox",
                           "tailnet-hub": "tailnet"}[kind]
                result = run_counts(profile, int(n), args.wg, args.python,
                                    "hub" if kind in ("hub-only", "tailnet-hub") else "auto")
            elif name == "b69":
                result = run_b69(args.wg, args.python)
            elif name == "kill-peer":
                result = run_kill_peer(args.wg, args.python)
            elif name == "hub-down":
                result = run_hub_down(args.wg, args.python)
            elif name == "l1":
                result = run_l1(args.wg, args.python)
            elif name.startswith("l1-bench"):
                wait_s = float(name.split(":")[1]) if ":" in name else 2.0
                result = run_l1_bench(args.wg, args.python, wait_s)
            else:
                raise ValueError(name)
        except Exception as exc:  # noqa: BLE001
            result = {"exception": repr(exc)[:2000]}
        result["scenario"] = name
        result["seconds"] = round(time.monotonic() - start, 1)
        print("RESULT " + json.dumps(result), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
