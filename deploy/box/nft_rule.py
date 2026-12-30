#!/usr/bin/env python3
"""Plan the firewall rule for the hub port in an nftables file (B35).

The box drops inbound traffic by default, so the hub port needs one accept rule for the
tailnet. This reads the file, finds the input chain (the one with ``hook input``) and
decides; it changes nothing but the output file it is given.

    python3 nft_rule.py CONF PORT OUT

Prints one line:

* ``PRESENT FAMILY TABLE CHAIN``  the file already has the rule; OUT is not written
* ``ADD FAMILY TABLE CHAIN``      OUT holds the file with the rule added after the last
                                  ``iifname "tailscale0"`` line of the chain
* ``NODROP``                      the input chain accepts by default: no rule is needed
* ``NOCHAIN``                     no input chain was found

Stdlib only; the installer runs it on the box.
"""

from __future__ import annotations

import re
import sys

RULE = 'iifname "tailscale0" ip saddr 100.64.0.0/10 tcp dport {port} accept'


def _code(line: str) -> str:
    return line.split("#", 1)[0]


def _chains(lines: list[str]) -> list[tuple[str, str, str, int, int]]:
    """Every chain as (family, table, name, first line, closing line)."""
    found: list[tuple[str, str, str, int, int]] = []
    table: tuple[str, str] | None = None
    depth = 0
    chain: tuple[str, int] | None = None
    for index, raw in enumerate(lines):
        line = _code(raw)
        if depth == 0:
            match = re.match(r"\s*table\s+(\S+)\s+(\S+)\s*\{", line)
            if match:
                table = (match.group(1), match.group(2))
        elif depth == 1 and table is not None:
            match = re.match(r"\s*chain\s+(\S+)\s*\{", line)
            if match:
                chain = (match.group(1), index)
        # A set such as { "end0", "eth0" } opens and closes on one line: net zero.
        depth += line.count("{") - line.count("}")
        if depth == 1 and chain is not None and line.strip() == "}" and table is not None:
            found.append((table[0], table[1], chain[0], chain[1], index))
            chain = None
        if depth <= 0:
            depth, table, chain = 0, None, None
    return found


def plan(text: str, port: int | str) -> tuple[str, str | None]:
    """Return ``(verdict line, new file text or None)``."""
    port = str(port)
    lines = text.split("\n")
    for family, table, name, start, end in _chains(lines):
        body = [_code(line) for line in lines[start : end + 1]]
        if not any(re.search(r"hook\s+input\b", line) for line in body):
            continue
        if not any(re.search(r"policy\s+drop\b", line) for line in body):
            return "NODROP", None
        port_re = r"tcp\s+dport\s+(\{[^}]*\b%s\b[^}]*\}|%s\b)" % (port, port)
        if any(
            'iifname "tailscale0"' in line and re.search(port_re, line) and "accept" in line
            for line in body
        ):
            return f"PRESENT {family} {table} {name}", None
        tailscale_lines = [start + k for k, line in enumerate(body) if 'iifname "tailscale0"' in line]
        if tailscale_lines:
            after = tailscale_lines[-1]
            indent = re.match(r"\s*", lines[after]).group(0)
            at = after + 1
        else:
            indent = re.match(r"\s*", lines[start]).group(0) + "  "
            at = end
        new = lines[:at] + [indent + RULE.format(port=port)] + lines[at:]
        return f"ADD {family} {table} {name}", "\n".join(new)
    return "NOCHAIN", None


def main(argv: list[str]) -> int:
    """Command line entry point (``nft_rule.py CONF PORT OUT``)."""
    if len(argv) != 3 or not argv[1].isdigit():
        print("usage: nft_rule.py CONF PORT OUT", file=sys.stderr)
        return 2
    with open(argv[0], encoding="utf-8") as handle:
        verdict, new_text = plan(handle.read(), argv[1])
    if new_text is not None:
        with open(argv[2], "w", encoding="utf-8") as handle:
            handle.write(new_text)
    print(verdict)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
