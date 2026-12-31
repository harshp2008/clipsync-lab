"""Direct or hub (plan Part 1b-d) in the network lab, with the real meshcore Node.

Skipped unless ``CLIPSYNC_NETLAB=1``. Each test is one scenario of ``route_lab.py`` in a
fresh lab. Every scenario asserts that no item was lost, applied twice, or changed.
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


def scenario(name: str) -> dict:
    cmd = [sys.executable, "-m", "tests.netlab.route_lab", "--python", sys.executable, name]
    if WG:
        cmd[3:3] = ["--wg", WG]
    res = subprocess.run(cmd, cwd=REPO, capture_output=True, text=True, timeout=900)
    lines = [ln for ln in res.stdout.splitlines() if ln.startswith("RESULT ")]
    assert lines, res.stdout[-2000:] + res.stderr[-2000:]
    result = json.loads(lines[-1][len("RESULT "):])
    assert "exception" not in result, result
    assert result["lost"] == [] and result["dups"] == [] and result["wrong"] == [], result
    assert result["errors"] == {}, result["errors"]
    return result


@pytest.mark.parametrize(("members", "direct"), [(2, True), (3, True), (5, True), (6, False)])
def test_home_lan_with_the_slow_box(members: int, direct: bool) -> None:
    r = scenario(f"lan:{members}")
    receivers = [f"m{i}" for i in range(1, members)]
    assert r["direct_ok"] == (receivers if direct else [])
    assert r["direct_failed"] == []
    if direct:
        assert sorted(r["box"]["stored"]["direct"]) == receivers, "the hub keeps the record"


def test_hub_only_setting_sends_nothing_direct() -> None:
    r = scenario("hub-only:3")
    assert r["direct_ok"] == [] and r["direct_failed"] == []
    assert r["box"]["stored"]["direct"] is None


@pytest.mark.skipif(WG is None, reason="the tailnet profile needs the wg tool")
@pytest.mark.parametrize(("members", "direct"), [(2, True), (3, False)])
def test_away_from_home(members: int, direct: bool) -> None:
    r = scenario(f"tailnet:{members}")
    receivers = [f"m{i}" for i in range(1, members)]
    assert r["direct_ok"] == (receivers if direct else [])


def test_b69_a_pair_that_cannot_reach_each_other_falls_back_to_the_hub() -> None:
    r = scenario("b69")
    first = [d for d in r["directs"] if d[0] == "m2"]
    assert first and not first[0][1], "m0 to m2 failed directly"
    assert any(d[0] == "m1" and d[1] for d in r["directs"])
    assert sum(1 for d in r["directs"] if d[0] == "m2") == 1, "not tried again for a while"


def test_a_receiver_killed_mid_send_gets_the_item_when_it_returns() -> None:
    r = scenario("kill-peer")
    assert r["m2_had_it_before_kill"] is False
    assert r["restarted_m2_last"] == 2 and set(r["restarted_m2_other_items"]) <= {1}


def test_the_hub_dies_and_comes_back() -> None:
    r = scenario("hub-down")
    assert r["member_hub"] in ("m0", "m1", "m2")


@pytest.mark.skipif(WG is None, reason="the tailnet profile needs the wg tool")
def test_l1_new_processes_in_a_used_tailnet_lab_connect() -> None:
    r = scenario("l1")
    assert r["restart_error"] is None, r["restart_error"]
