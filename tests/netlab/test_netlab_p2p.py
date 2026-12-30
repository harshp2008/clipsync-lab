"""Functional checks of the network lab and the peer-to-peer prototype (2026-12-31).

Skipped unless ``CLIPSYNC_NETLAB=1``: they build network namespaces through rootlesskit and run
one Python process per device, so they stay out of the normal suite (run them on their own).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys

import pytest

pytestmark = pytest.mark.netlab

if os.environ.get("CLIPSYNC_NETLAB") != "1":
    pytest.skip("network lab tests: set CLIPSYNC_NETLAB=1", allow_module_level=True)
if shutil.which("rootlesskit") is None:
    pytest.skip("rootlesskit is not installed", allow_module_level=True)

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
WG = os.environ.get("CLIPSYNC_NETLAB_WG") or shutil.which("wg")


def _bench(*args: str) -> list[dict]:
    cmd = [sys.executable, "-m", "tests.netlab.p2p_bench", "--quick", "--json", *args]
    if WG:
        cmd += ["--wg", WG]
    res = subprocess.run(cmd, cwd=REPO, capture_output=True, text=True, timeout=600)
    assert res.returncode == 0, res.stdout[-2000:] + res.stderr[-2000:]
    lines = [ln for ln in res.stdout.splitlines() if ln.startswith("RESULTS ")]
    assert lines, res.stdout[-2000:]
    return json.loads(lines[-1][len("RESULTS "):])


def _check(results: list[dict], profile: str, members: int) -> None:
    topologies = {r["topology"] for r in results}
    assert topologies == {"relay", "member-hub", "p2p"}
    for r in results:
        assert r["profile"] == profile and r["members"] == members
        # Every other member got the clip, once, with exactly the bytes the sender sent:
        # the hub forwards the frame untouched (no decrypt, no re-encode, no re-compress).
        assert len(r["lat"]) == members - 1
        assert r["identical"], r
        assert r["dups"] == 0
        assert 0 < r["lat_first"] <= r["lat_last"] < 60
    # The text clips are faster than the image clips in every topology.
    for topo in topologies:
        text = max(r["lat_last"] for r in results if r["topology"] == topo and r["payload"] == "text")
        image = min(r["lat_last"] for r in results if r["topology"] == topo and r["payload"] != "text")
        assert text < image


def test_lan_three_members() -> None:
    _check(_bench("--profiles", "lan", "--members", "3"), "lan", 3)


@pytest.mark.skipif(WG is None, reason="the tailnet profile needs the wg tool")
def test_tailnet_three_members() -> None:
    _check(_bench("--profiles", "tailnet", "--members", "3"), "tailnet", 3)


def test_lan_two_members_direct_is_one_air_path() -> None:
    """With two members on Wi-Fi and a wired hub, direct and hub cross the air the same number
    of times (twice), so an image takes about as long both ways (within 35 %)."""
    res = _bench("--profiles", "lan", "--members", "2", "--topologies", "relay", "p2p")
    img = {r["topology"]: r["lat_last"] for r in res if r["payload"] != "text"}
    assert abs(img["relay"] - img["p2p"]) / img["p2p"] < 0.35, img
