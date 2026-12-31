# Network lab (`tests/netlab/`)

A rootless network lab: one Linux network namespace per device, a bridge as the switch, `tc netem` for
the link, kernel WireGuard for the tailnet profile. Started 2026-12-31 for the peer-to-peer research
(`docs/research/p2p-vs-hub.md`); it is the first piece of build plan Part 1b.

* `lab.py`: the lab (namespaces, links, shaping, WireGuard mesh, ping). Profiles `lan`, `lan-wifibox`, `lan-slowbox`,
  `tailnet`.
* `benchnode.py`: one device (relay hub, hub member, or peer-to-peer mesh node) with real meshcore
  and clipsync frames, driven by JSON lines on stdin and stdout.
* `p2p_bench.py`: the measurement (relay, member-hub, p2p at 2, 3, 5 members; text and images).
* `test_netlab_p2p.py`: functional checks; skipped unless `CLIPSYNC_NETLAB=1`.

Needs: `rootlesskit` (Ubuntu package; it has the AppArmor profile that lets it make a user namespace,
which plain `unshare -U` may not on Ubuntu 24.04 and later), `iproute2`, and for the tailnet profile
the `wg` tool (`wireguard-tools`; `apt-get download wireguard-tools && dpkg -x` is enough, no root).
No sudo, nothing on the host network changes, nothing is left behind when the run ends.

```bash
# functional check (about a minute)
CLIPSYNC_NETLAB=1 CLIPSYNC_NETLAB_WG=/path/to/wg python -m pytest tests/netlab -q
# the measurement (about 40 minutes; set the work-queue QUIET file first)
python -m tests.netlab.p2p_bench --wg /path/to/wg --out results.jsonl
python -m tests.netlab.p2p_summary results.jsonl
```

Run it on its own, one at a time: every device is a Python process and the shaping is per packet.
