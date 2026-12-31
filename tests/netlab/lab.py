"""A rootless network lab: one network namespace per device, one switch, real links.

Research tool of 2026-12-31 (peer to peer or hub), the first piece of build plan Part 1b.
It must run as root of a **user** namespace (``rootlesskit``, see ``inlab()``); it never needs
sudo and never touches the host's network. Ubuntu 24.04+ blocks plain ``unshare -U`` for
unconfined programs (AppArmor ``apparmor_restrict_unprivileged_userns``); ``rootlesskit`` has
an AppArmor profile that allows it, so the lab enters the user namespace through it.

Each device is a holder process (``unshare -n sleep``) whose network namespace the lab fills:
a veth pair to the switch namespace (a Linux bridge), addresses, ``tc netem`` shaping, and for
the tailnet profile a kernel WireGuard full mesh on top.

Profiles (see ``docs/research/p2p-vs-hub.md`` for why these numbers):

``lan``  home Wi-Fi. Every Wi-Fi device shares **one** airtime budget: all their traffic in
         both directions goes through one ``ifb`` with one netem rate, so a packet from one
         Wi-Fi device to another crosses the air twice (up to the access point, down to the
         peer), as in infrastructure Wi-Fi. A wired device (the box) skips the air.
``tailnet`` devices in different places on the internet: each has its own access link (rate up
         and down, one-way delay), and every pair talks over WireGuard (kernel module; the real
         tailnet uses wireguard-go in user space, which costs more CPU).
"""

from __future__ import annotations

import dataclasses
import os
import shutil
import subprocess
import sys
import time
from typing import Iterable, Sequence

TC = shutil.which("tc") or "/usr/sbin/tc"
IP = shutil.which("ip") or "/usr/sbin/ip"


@dataclasses.dataclass(frozen=True)
class LinkShape:
    """Shaping of one device's access link (tailnet profile) or the shared air (lan)."""

    up_mbit: float
    down_mbit: float
    one_way_ms: float
    jitter_ms: float = 0.0


@dataclasses.dataclass(frozen=True)
class Profile:
    name: str
    #: lan: the shared Wi-Fi air (up_mbit is the whole airtime, both directions together)
    air: LinkShape | None = None
    #: tailnet: access link per device kind
    access: dict[str, LinkShape] = dataclasses.field(default_factory=dict)
    wireguard: bool = False
    #: lan: the box is on Wi-Fi too (shares the air) instead of on a cable
    box_on_air: bool = False
    #: lan: cap the box's own throughput (both directions), standing in for a slow box
    box_cap: LinkShape | None = None


PROFILES: dict[str, Profile] = {
    # Home Wi-Fi 5 at a realistic 100 Mbit/s of shared airtime, 1.5 ms per air pass.
    "lan": Profile(name="lan", air=LinkShape(up_mbit=100, down_mbit=100, one_way_ms=1.5)),
    # The same with the box capped at 18 Mbit/s each way. The real path through the box moved
    # about 1.1 MB/s end to end on 2026-12-18 (8 MB image, 14 MB frame, about 13 s); the hub
    # stores the whole frame before it sends it on, so that is about 2.2 MB/s per hop, if the
    # box is what limits it.
    "lan-slowbox": Profile(name="lan-slowbox", air=LinkShape(up_mbit=100, down_mbit=100, one_way_ms=1.5),
                           box_cap=LinkShape(up_mbit=18, down_mbit=18, one_way_ms=0.1)),
    # The same, with the box on Wi-Fi (how it is connected at home is not recorded).
    "lan-wifibox": Profile(name="lan-wifibox", air=LinkShape(up_mbit=100, down_mbit=100, one_way_ms=1.5),
                           box_on_air=True),
    # Away from home: phones and laptops on 4G (10 up / 40 down, 15 ms to the internet core),
    # the box at home on fibre (100 / 100, 3 ms).
    "tailnet": Profile(
        name="tailnet",
        access={
            "device": LinkShape(up_mbit=10, down_mbit=40, one_way_ms=15),
            "box": LinkShape(up_mbit=100, down_mbit=100, one_way_ms=3),
        },
        wireguard=True,
    ),
}


@dataclasses.dataclass
class Device:
    name: str
    kind: str  # "device" (Wi-Fi / 4G) or "box" (wired / fibre)
    index: int
    holder: subprocess.Popen[bytes]

    @property
    def pid(self) -> int:
        return self.holder.pid

    @property
    def underlay_ip(self) -> str:
        return f"10.10.0.{10 + self.index}"

    @property
    def overlay_ip(self) -> str:
        return f"10.99.0.{10 + self.index}"


def inlab() -> bool:
    """True when running as root of a user namespace (inside rootlesskit)."""
    try:
        with open("/proc/self/uid_map") as fh:
            first = fh.read().split()
    except OSError:
        return False
    # Inside rootlesskit: "0 <our uid> 1 ..."; on the host: "0 0 4294967295".
    return os.getuid() == 0 and len(first) >= 3 and first[1] != "0"


def reexec_in_lab(argv: Sequence[str]) -> int:
    """Run ``argv`` (a python command) as root of a fresh user namespace via rootlesskit."""
    rk = shutil.which("rootlesskit")
    if rk is None:
        raise RuntimeError("rootlesskit not found (Ubuntu: apt install rootlesskit)")
    cmd = [rk, "--net=host", *argv]
    return subprocess.call(cmd)


def _run(cmd: Sequence[str], check: bool = True) -> subprocess.CompletedProcess[str]:
    res = subprocess.run(list(cmd), capture_output=True, text=True)
    if check and res.returncode != 0:
        raise RuntimeError(f"{' '.join(cmd)} failed ({res.returncode}): {res.stderr.strip()}")
    return res


class Lab:
    """The switch, the devices and their links. Use as a context manager."""

    def __init__(self, profile: Profile, wg_bin: str | None = None) -> None:
        if not inlab():
            raise RuntimeError("the lab must run inside rootlesskit (see reexec_in_lab)")
        self.profile = profile
        self.wg_bin = wg_bin or shutil.which("wg")
        if profile.wireguard and not self.wg_bin:
            raise RuntimeError("the tailnet profile needs the wg tool (wireguard-tools)")
        self.switch = self._holder()
        self.devices: list[Device] = []
        self._ns(self.switch.pid, IP, "link", "set", "lo", "up")
        self._ns(self.switch.pid, IP, "link", "add", "br0", "type", "bridge")
        self._ns(self.switch.pid, IP, "link", "set", "br0", "up")
        if profile.air is not None:
            air = profile.air
            self._ns(self.switch.pid, IP, "link", "add", "ifb0", "type", "ifb")
            self._ns(self.switch.pid, IP, "link", "set", "ifb0", "up")
            self._ns(self.switch.pid, TC, "qdisc", "add", "dev", "ifb0", "root", "netem",
                     *self._netem(air.up_mbit, air.one_way_ms, air.jitter_ms))

    # -- plumbing ------------------------------------------------------------------------

    @staticmethod
    def _holder() -> subprocess.Popen[bytes]:
        proc = subprocess.Popen(["unshare", "-n", "sleep", "infinity"])
        # Wait until the child is in its own namespace.
        me = os.readlink("/proc/self/ns/net")
        for _ in range(200):
            try:
                if os.readlink(f"/proc/{proc.pid}/ns/net") != me:
                    return proc
            except OSError:
                pass
            time.sleep(0.01)
        proc.kill()
        raise RuntimeError("namespace holder did not start")

    @staticmethod
    def _ns(pid: int, *cmd: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        return _run(["nsenter", "-t", str(pid), "-n", *cmd], check=check)

    @staticmethod
    def _netem(rate_mbit: float, one_way_ms: float, jitter_ms: float) -> list[str]:
        args = ["delay", f"{one_way_ms}ms"]
        if jitter_ms:
            args += [f"{jitter_ms}ms", "distribution", "normal"]
        return [*args, "rate", f"{rate_mbit}mbit", "limit", "4000"]

    def ns_cmd(self, dev: Device, *cmd: str) -> list[str]:
        """The command line that runs ``cmd`` inside ``dev``'s namespace."""
        return ["nsenter", "-t", str(dev.pid), "-n", *cmd]

    # -- devices -------------------------------------------------------------------------

    def add(self, name: str, kind: str = "device") -> Device:
        dev = Device(name=name, kind=kind, index=len(self.devices), holder=self._holder())
        port, inner = f"p{dev.index}", f"v{dev.index}"
        sw = self.switch.pid
        self._ns(sw, IP, "link", "add", port, "type", "veth", "peer", "name", inner)
        self._ns(sw, IP, "link", "set", inner, "netns", str(dev.pid))
        self._ns(sw, IP, "link", "set", port, "master", "br0")
        self._ns(sw, IP, "link", "set", port, "up")
        self._ns(dev.pid, IP, "link", "set", "lo", "up")
        self._ns(dev.pid, IP, "link", "set", inner, "name", "eth0")
        self._ns(dev.pid, IP, "addr", "add", f"{dev.underlay_ip}/24", "dev", "eth0")
        self._ns(dev.pid, IP, "link", "set", "eth0", "up")
        p = self.profile
        if p.air is not None and (kind == "device" or p.box_on_air):
            # Both directions of this Wi-Fi device through the one shared air.
            self._ns(sw, TC, "qdisc", "add", "dev", port, "clsact")
            for hook in ("ingress", "egress"):
                self._ns(sw, TC, "filter", "add", "dev", port, hook, "matchall",
                         "action", "mirred", "egress", "redirect", "dev", "ifb0")
        elif p.box_cap is not None and kind == "box":
            cap = p.box_cap
            self._ns(dev.pid, TC, "qdisc", "add", "dev", "eth0", "root", "netem",
                     *self._netem(cap.up_mbit, cap.one_way_ms, cap.jitter_ms))
            self._ns(sw, TC, "qdisc", "add", "dev", port, "root", "netem",
                     *self._netem(cap.down_mbit, cap.one_way_ms, cap.jitter_ms))
        elif p.access:
            shape = p.access[kind]
            # Up: the device's own egress. Down: the switch port's egress towards it.
            self._ns(dev.pid, TC, "qdisc", "add", "dev", "eth0", "root", "netem",
                     *self._netem(shape.up_mbit, shape.one_way_ms, shape.jitter_ms))
            self._ns(sw, TC, "qdisc", "add", "dev", port, "root", "netem",
                     *self._netem(shape.down_mbit, shape.one_way_ms, shape.jitter_ms))
        self.devices.append(dev)
        return dev

    def finish(self) -> None:
        """After every ``add``: build the WireGuard mesh when the profile wants one."""
        if not self.profile.wireguard:
            return
        assert self.wg_bin is not None
        keys: dict[str, tuple[str, str]] = {}
        for dev in self.devices:
            priv = _run([self.wg_bin, "genkey"]).stdout.strip()
            pub = subprocess.run([self.wg_bin, "pubkey"], input=priv, capture_output=True,
                                 text=True, check=True).stdout.strip()
            keys[dev.name] = (priv, pub)
        for dev in self.devices:
            priv, _ = keys[dev.name]
            keyfile = f"/tmp/netlab-wg-{os.getpid()}-{dev.index}.key"
            fd = os.open(keyfile, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as fh:
                fh.write(priv)
            try:
                self._ns(dev.pid, IP, "link", "add", "wg0", "type", "wireguard")
                self._ns(dev.pid, self.wg_bin, "set", "wg0", "listen-port", "51820",
                         "private-key", keyfile)
            finally:
                os.unlink(keyfile)
            for other in self.devices:
                if other is dev:
                    continue
                self._ns(dev.pid, self.wg_bin, "set", "wg0", "peer", keys[other.name][1],
                         "endpoint", f"{other.underlay_ip}:51820",
                         "allowed-ips", f"{other.overlay_ip}/32")
            self._ns(dev.pid, IP, "addr", "add", f"{dev.overlay_ip}/24", "dev", "wg0")
            self._ns(dev.pid, IP, "link", "set", "wg0", "up")

    def ip_of(self, dev: Device) -> str:
        """The address the apps use: the WireGuard address on the tailnet, else the LAN one."""
        return dev.overlay_ip if self.profile.wireguard else dev.underlay_ip

    def ping(self, src: Device, dst: Device, count: int = 5) -> float:
        """Average ping RTT in ms from ``src`` to ``dst`` (app address), after one warm-up
        ping (the first one over WireGuard also does the handshake)."""
        self._ns(src.pid, "ping", "-c", "1", "-W", "2", self.ip_of(dst), check=False)
        res = self._ns(src.pid, "ping", "-c", str(count), "-i", "0.2", "-q", self.ip_of(dst),
                       check=False)
        for line in res.stdout.splitlines():
            if "min/avg/max" in line:
                return float(line.split("=")[1].split("/")[1])
        raise RuntimeError(f"ping {src.name} -> {dst.name} failed: {res.stdout} {res.stderr}")

    # -- teardown ------------------------------------------------------------------------

    def close(self) -> None:
        for proc in [*(d.holder for d in self.devices), self.switch]:
            proc.kill()
        for proc in [*(d.holder for d in self.devices), self.switch]:
            proc.wait(timeout=5)
        self.devices.clear()

    def __enter__(self) -> Lab:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


def devices_for(n_members: int, with_box: bool) -> Iterable[tuple[str, str]]:
    if with_box:
        yield ("box", "box")
    for i in range(n_members):
        yield (f"m{i}", "device")


if __name__ == "__main__":  # quick self-check: python -m tests.netlab.lab
    if not inlab():
        sys.exit(reexec_in_lab([sys.executable, "-m", "tests.netlab.lab", *sys.argv[1:]]))
    wg = sys.argv[1] if len(sys.argv) > 1 else None
    for prof in PROFILES.values():
        with Lab(prof, wg_bin=wg) as lab:
            box = lab.add("box", "box")
            a, b = lab.add("m0"), lab.add("m1")
            lab.finish()
            print(prof.name, "m0->m1 %.2f ms" % lab.ping(a, b), "m0->box %.2f ms" % lab.ping(a, box))
