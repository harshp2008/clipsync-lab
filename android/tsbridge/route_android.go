package tsbridge

import "tailscale.com/net/netmon"

func setDefaultRoute(ifName string) { netmon.UpdateLastKnownDefaultRouteInterface(ifName) }
