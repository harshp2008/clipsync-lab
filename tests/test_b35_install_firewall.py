"""B35: the installer adds the tailnet accept rule for the hub port, once, and says why not.

Runs ``deploy/box/nft_rule.py`` on the box's real firewall file (before the rule was added
by hand) and on small variations.
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "deploy" / "box" / "nft_rule.py"
BOX_CONF = (ROOT / "tests" / "vectors" / "box-nftables-before-b35.conf").read_text()
RULE = 'iifname "tailscale0" ip saddr 100.64.0.0/10 tcp dport 48765 accept'

_spec = importlib.util.spec_from_file_location("nft_rule", SCRIPT)
nft_rule = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(nft_rule)


def test_adds_the_rule_after_the_last_tailscale_line_and_nothing_else_changes() -> None:
    verdict, new = nft_rule.plan(BOX_CONF, 48765)
    assert verdict == "ADD inet filter input"
    old_lines, new_lines = BOX_CONF.split("\n"), new.split("\n")
    assert len(new_lines) == len(old_lines) + 1
    added = [line for line in new_lines if line not in old_lines]
    assert [line.strip() for line in added] == [RULE]
    # Indented like its neighbours, right after the tailnet SSH rule of the input chain.
    at = new_lines.index(added[0])
    assert new_lines[at - 1].strip() == (
        'iifname "tailscale0" ip6 saddr fd7a:115c:a1e0::/48 tcp dport 22 accept'
    )
    assert added[0].startswith("    iifname")
    # Everything else is the same text in the same order.
    assert [line for line in new_lines if line != added[0]] == old_lines


def test_a_second_run_finds_the_rule_and_changes_nothing() -> None:
    _, new = nft_rule.plan(BOX_CONF, 48765)
    verdict, again = nft_rule.plan(new, 48765)
    assert verdict == "PRESENT inet filter input"
    assert again is None


def test_the_port_inside_a_set_counts_as_present() -> None:
    text = BOX_CONF.replace(
        'iifname "tailscale0" ip saddr 100.64.0.0/10 tcp dport 22 accept',
        'iifname "tailscale0" ip saddr 100.64.0.0/10 tcp dport { 22, 48765 } accept',
    )
    assert nft_rule.plan(text, 48765)[0].startswith("PRESENT")
    assert nft_rule.plan(text, 48766)[0].startswith("ADD")


def test_a_comment_mentioning_the_port_is_not_the_rule() -> None:
    text = BOX_CONF.replace("    udp sport 67", "    # tcp dport 48765 accept (iifname \"tailscale0\")\n    udp sport 67")
    assert nft_rule.plan(text, 48765)[0].startswith("ADD")


def test_no_rule_is_needed_when_the_input_chain_accepts_by_default() -> None:
    text = BOX_CONF.replace("policy drop;\n    ct state", "policy accept;\n    ct state", 1)
    assert nft_rule.plan(text, 48765) == ("NODROP", None)


def test_a_file_without_an_input_chain_is_reported() -> None:
    text = "table inet filter {\n  chain output {\n    type filter hook output priority 0; policy accept;\n  }\n}\n"
    assert nft_rule.plan(text, 48765) == ("NOCHAIN", None)


def test_without_any_tailscale_line_the_rule_goes_at_the_end_of_the_chain() -> None:
    text = (
        "table inet filter {\n"
        "  chain input {\n"
        "    type filter hook input priority 0; policy drop;\n"
        "    iif \"lo\" accept\n"
        "  }\n"
        "}\n"
    )
    verdict, new = nft_rule.plan(text, 48765)
    assert verdict == "ADD inet filter input"
    lines = new.split("\n")
    assert lines[3].strip() == 'iif "lo" accept'
    assert lines[4].strip() == RULE
    assert lines[5] == "  }"


def test_command_line_writes_only_when_it_adds(tmp_path: Path) -> None:
    conf = tmp_path / "nftables.conf"
    conf.write_text(BOX_CONF)
    out = tmp_path / "out.conf"
    done = subprocess.run(
        [sys.executable, "-B", str(SCRIPT), str(conf), "48765", str(out)],
        capture_output=True, text=True, timeout=30,
    )
    assert done.stdout.strip() == "ADD inet filter input"
    assert RULE in out.read_text()
    assert conf.read_text() == BOX_CONF  # the input is never touched

    out2 = tmp_path / "out2.conf"
    done = subprocess.run(
        [sys.executable, "-B", str(SCRIPT), str(out), "48765", str(out2)],
        capture_output=True, text=True, timeout=30,
    )
    assert done.stdout.strip() == "PRESENT inet filter input"
    assert not out2.exists()


def test_the_installer_drops_the_network_online_lines_from_the_installed_unit() -> None:
    """B36: an empty After=/Wants= in a drop-in did not remove them on systemd 257."""
    import re
    import subprocess

    script = (ROOT / "deploy" / "box" / "install.sh").read_text()
    assert "[Unit]\nAfter=\nWants=\n" not in script, "the drop-in reset does not work"
    assert "[Unit]\nAfter=tailscaled.service\n" in script
    assert "ExecStartPre=/usr/bin/python3 -B $APP/wait_for_address.py $BIND 60" in script
    expression = re.search(r"^unit_filter='(.*)'$", script, re.M).group(1)
    unit = (ROOT / "deploy" / "clipsync-relay.service").read_text()
    assert "After=network-online.target" in unit and "Wants=network-online.target" in unit
    filtered = subprocess.run(
        ["sed", expression], input=unit, capture_output=True, text=True, check=True
    ).stdout
    assert "network-online" not in filtered
    # Only those two lines are gone.
    assert filtered.splitlines() == [
        line
        for line in unit.splitlines()
        if line not in ("After=network-online.target", "Wants=network-online.target")
    ]
    assert "nft_rule.py" in (ROOT / "scripts" / "box_bundle.sh").read_text()
