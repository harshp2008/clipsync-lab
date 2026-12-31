"""The direct-or-hub rule (meshcore.route), case by case from docs/research/p2p-vs-hub.md."""

from __future__ import annotations

import pytest

from meshcore.route import (
    NET_LAN,
    NET_TAILNET,
    ROUTE_HUB,
    RouteSettings,
    network_of_host,
    plan_route,
)

IMG = 2_000_000
AUTO = RouteSettings()


def lan(*ids: str) -> dict[str, str]:
    return {d: NET_LAN for d in ids}


def tail(*ids: str) -> dict[str, str]:
    return {d: NET_TAILNET for d in ids}


@pytest.mark.parametrize(
    ("receivers", "reach", "direct", "hub"),
    [
        # Research table 3.2 (home Wi-Fi, box as slow as it is): direct at 2, 3 and 5 devices.
        (["b"], lan("b"), ("b",), ()),
        (["b", "c"], lan("b", "c"), ("b", "c"), ()),
        (["b", "c", "d", "e"], lan("b", "c", "d", "e"), ("b", "c", "d", "e"), ()),
        # 6 devices on the LAN: past the measured range, the hub.
        (["b", "c", "d", "e", "f"], lan(*"bcdef"), (), ("b", "c", "d", "e", "f")),
        # Table 3.4 (away, 4G): direct at 2 devices, the hub from 3.
        (["b"], tail("b"), ("b",), ()),
        (["b", "c"], tail("b", "c"), (), ("b", "c")),
        (["b", "c", "d", "e"], tail(*"bcde"), (), ("b", "c", "d", "e")),
        # Mixed: the LAN receivers direct, the tailnet ones through the hub.
        (["b", "c", "d"], {**lan("b", "c"), **tail("d")}, ("b", "c"), ("d",)),
        # A receiver that cannot take a connection (a phone today) goes through the hub.
        (["b", "phone"], {**lan("b"), "phone": None}, ("b",), ("phone",)),
        (["phone"], {"phone": None}, (), ("phone",)),
        # Nobody known: the hub.
        (["x"], {}, (), ("x",)),
    ],
)
def test_the_rule_for_images(receivers, reach, direct, hub) -> None:
    plan = plan_route(receivers, reach, IMG, AUTO)
    assert (plan.direct, plan.hub) == (direct, hub), plan.reason


def test_a_fast_hub_wins_from_three_devices_at_home() -> None:
    fast = RouteSettings(hub_is_fast=True)
    assert plan_route(["b"], lan("b"), IMG, fast).direct == ("b",)
    plan = plan_route(["b", "c"], lan("b", "c"), IMG, fast)
    assert plan.direct == () and plan.hub == ("b", "c")


def test_hub_only_setting_is_todays_behaviour() -> None:
    hub_only = RouteSettings(mode=ROUTE_HUB)
    plan = plan_route(["b", "c"], lan("b", "c"), IMG, hub_only, open_links=["b", "c"])
    assert plan.direct == () and plan.hub == ("b", "c")


def test_small_items_never_wait_for_a_connection() -> None:
    plan = plan_route(["b", "c"], lan("b", "c"), 600, AUTO)
    assert plan.direct == () and plan.hub == ("b", "c")
    plan = plan_route(["b", "c"], lan("b", "c"), 600, AUTO, open_links=["b"])
    assert plan.direct == ("b",) and plan.hub == ("c",)


def test_the_hub_itself_gets_it_on_the_hub_link() -> None:
    plan = plan_route(["b", "c"], lan("b", "c"), IMG, AUTO, hub_id="b")
    assert plan.direct == ("c",) and plan.hub == ("b",)


def test_receivers_are_deduplicated_and_ordered() -> None:
    plan = plan_route(["c", "b", "c"], lan("b", "c"), IMG, AUTO)
    assert plan.direct == ("b", "c")


@pytest.mark.parametrize(
    ("host", "kind", "net"),
    [
        ("192.168.1.20", None, NET_LAN),
        ("10.0.0.5", None, NET_LAN),
        ("127.0.0.1", None, NET_LAN),
        ("100.101.102.103", None, NET_TAILNET),
        ("fd7a:115c:a1e0::1", None, NET_TAILNET),
        ("[fd7a:115c:a1e0::1]", None, NET_TAILNET),
        ("laptop.tail1234.ts.net", None, NET_TAILNET),
        ("8.8.8.8", None, NET_TAILNET),
        ("10.99.0.11", "tailnet", NET_TAILNET),
        ("100.101.102.103", "lan", NET_LAN),
    ],
)
def test_network_of_an_address(host, kind, net) -> None:
    assert network_of_host(host, kind) == net


def test_bad_settings_are_refused() -> None:
    with pytest.raises(ValueError):
        RouteSettings(mode="direct")
    with pytest.raises(ValueError):
        RouteSettings(lan_direct_max=0)
