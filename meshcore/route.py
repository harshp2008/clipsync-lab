"""Direct or hub, per item: the rule of ``docs/research/p2p-vs-hub.md`` (plan Part 1b-d).

Decided 2026-12-31 (Harsh, 06:03 IST: build the recommended rule, behind a setting with
"hub only" as the fallback). In one line: **direct below 3 devices everywhere; on the
home LAN direct up to 5 devices while the box is the slow path; through the hub from 3
devices when a receiver can only be reached over the tailnet.** The choice is made per
item from the devices it goes to, not from how many devices are on the network.

This module is pure: it only decides. :mod:`meshcore.peers` sends, and falls back to the
hub when a direct send fails (B69: two devices on one access-point radio may not reach
each other). The hub stays the record keeper: it gets every item after the direct sends,
marked with who already has it, stores it for devices that join later, and forwards it
to everyone else.

Undo: ``route = "hub"`` in the config (today's behaviour, everything through the hub).
"""

from __future__ import annotations

import dataclasses
import ipaddress
from typing import Iterable, Mapping

__all__ = [
    "NET_LAN",
    "NET_TAILNET",
    "ROUTE_AUTO",
    "ROUTE_HUB",
    "ROUTE_MODES",
    "Plan",
    "RouteSettings",
    "SMALL_ITEM_BYTES",
    "network_of_host",
    "plan_route",
]

ROUTE_HUB = "hub"  # everything through the hub, as before 2026-12-31
ROUTE_AUTO = "auto"  # the rule below
ROUTE_MODES = (ROUTE_HUB, ROUTE_AUTO)

NET_LAN = "lan"  # a home LAN or hotspot address: one hop through the access point
NET_TAILNET = "tailnet"  # only reachable through the tailnet (away from home)

# Text and other small items: the research found no difference worth having (0 to 6 ms),
# so they never wait for a new connection: direct only over a peer link that is already
# open, else the hub.
SMALL_ITEM_BYTES = 64 * 1024

_TAILNET_V4 = ipaddress.ip_network("100.64.0.0/10")
_TAILNET_V6 = ipaddress.ip_network("fd7a:115c:a1e0::/48")


@dataclasses.dataclass(frozen=True)
class RouteSettings:
    """The rule's numbers, from the research tables (devices counted with the sender)."""

    mode: str = ROUTE_AUTO
    #: on the home LAN, direct to every receiver up to this many devices in all, while
    #: the hub is the slow path it is today (the box: 3.4 to 5.2 times slower for images)
    lan_direct_max: int = 5
    #: when the hub path is fast (a wired hub that keeps up with the Wi-Fi), the hub wins
    #: images from 3 devices, so direct only up to 2
    hub_is_fast: bool = False
    #: over the tailnet, direct only up to this many devices (2: one receiver)
    tailnet_direct_max: int = 2

    def __post_init__(self) -> None:
        if self.mode not in ROUTE_MODES:
            raise ValueError(f"route must be one of {ROUTE_MODES}, got {self.mode!r}")
        for name in ("lan_direct_max", "tailnet_direct_max"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(f"{name} must be a whole number of devices >= 1")

    @property
    def lan_max(self) -> int:
        return 2 if self.hub_is_fast else self.lan_direct_max


@dataclasses.dataclass(frozen=True)
class Plan:
    """Who gets the item straight from the sender, and who through the hub."""

    direct: tuple[str, ...]
    hub: tuple[str, ...]
    reason: str


def network_of_host(host: str, kind: str | None = None) -> str:
    """``lan`` or ``tailnet`` for an address. An explicit kind wins; else the IP range
    (Tailscale's 100.64.0.0/10 and fd7a:115c:a1e0::/48 are the tailnet, private and
    loopback addresses are the LAN); a name ending in ``.ts.net`` is the tailnet; any
    other name or public address counts as the tailnet (the careful choice: it sends
    several receivers through the hub)."""
    if kind in ("lan", "hotspot"):
        return NET_LAN
    if kind == "tailnet":
        return NET_TAILNET
    name = host.strip("[]").lower()
    try:
        ip = ipaddress.ip_address(name)
    except ValueError:
        return NET_TAILNET
    if ip in _TAILNET_V4 or ip in _TAILNET_V6:
        return NET_TAILNET
    if ip.is_private or ip.is_loopback or ip.is_link_local:
        return NET_LAN
    return NET_TAILNET


def plan_route(
    receivers: Iterable[str],
    reach: Mapping[str, str | None],
    nbytes: int,
    settings: RouteSettings,
    *,
    open_links: Iterable[str] = (),
    hub_id: str | None = None,
) -> Plan:
    """Decide the path for one item.

    ``receivers``: the devices it goes to (the share-to list, minus devices that do not
    receive from the sender), without the sender. ``reach[d]``: ``lan`` or ``tailnet``
    when ``d`` can take a direct connection (it said so in its hello, it has an address,
    and it has not just failed one), ``None`` when it cannot (a phone today: no server).
    ``open_links``: receivers with a direct link up right now. ``hub_id``: the current
    hub; a receiver that is the hub gets the item on the hub link anyway.
    """
    targets = sorted(dict.fromkeys(r for r in receivers))
    if settings.mode == ROUTE_HUB or not targets:
        return Plan((), tuple(targets), "hub only (setting)" if targets else "no receivers")
    open_set = set(open_links)
    able = {d: reach.get(d) for d in targets if d != hub_id}
    able = {d: net for d, net in able.items() if net in (NET_LAN, NET_TAILNET)}
    if nbytes <= SMALL_ITEM_BYTES:
        direct = tuple(d for d in targets if d in able and d in open_set)
        return _plan(targets, direct, "small item: an open direct link or the hub, never a wait")
    devices = 1 + len(targets)
    if len(targets) == 1:
        direct = tuple(d for d in targets if d in able)
        return _plan(targets, direct, "one receiver: direct when it answers")
    lan = [d for d in targets if able.get(d) == NET_LAN]
    tailnet = [d for d in targets if able.get(d) == NET_TAILNET]
    direct_list: list[str] = []
    reasons = []
    if lan:
        if devices <= settings.lan_max:
            direct_list += lan
            reasons.append(f"home LAN, {devices} devices <= {settings.lan_max}: direct")
        else:
            reasons.append(f"home LAN, {devices} devices > {settings.lan_max}: hub")
    if tailnet:
        if devices <= settings.tailnet_direct_max:
            direct_list += tailnet
            reasons.append("tailnet, one receiver: direct")
        else:
            reasons.append(f"tailnet, {devices} devices: hub")
    return _plan(targets, tuple(sorted(direct_list)), "; ".join(reasons) or "nobody direct")


def _plan(targets: list[str], direct: tuple[str, ...], reason: str) -> Plan:
    chosen = set(direct)
    return Plan(direct, tuple(d for d in targets if d not in chosen), reason)
