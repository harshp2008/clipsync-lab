// The interface list handed over by the app. The approach (Java's NetworkInterface, passed to
// netmon.RegisterInterfaceGetter) is the one Tailscale's Android app uses; see NOTICE.

package tsbridge

import (
	"encoding/json"
	"errors"
	"net"
	"net/netip"

	"tailscale.com/net/netmon"
)

type jsonInterface struct {
	Name         string   `json:"name"`
	Index        int      `json:"index"`
	MTU          int      `json:"mtu"`
	Up           bool     `json:"up"`
	Loopback     bool     `json:"loopback"`
	PointToPoint bool     `json:"pointToPoint"`
	Multicast    bool     `json:"multicast"`
	Addrs        []string `json:"addrs"` // "192.168.1.6/24"
}

func interfaces() ([]netmon.Interface, error) {
	hostMu.Lock()
	host := currentHost
	hostMu.Unlock()
	if host == nil {
		return nil, errors.New("tsbridge: no host")
	}
	return parseInterfaces(host.InterfacesJSON())
}

func parseInterfaces(s string) ([]netmon.Interface, error) {
	var list []jsonInterface
	if err := json.Unmarshal([]byte(s), &list); err != nil {
		return nil, errors.New("tsbridge: bad interface list")
	}
	out := make([]netmon.Interface, 0, len(list))
	for _, i := range list {
		var flags net.Flags
		if i.Up {
			flags |= net.FlagUp | net.FlagRunning
		}
		if i.Loopback {
			flags |= net.FlagLoopback
		}
		if i.PointToPoint {
			flags |= net.FlagPointToPoint
		}
		if i.Multicast {
			flags |= net.FlagMulticast
		}
		ni := netmon.Interface{
			Interface: &net.Interface{Name: i.Name, Index: i.Index, MTU: i.MTU, Flags: flags},
			// Never nil: netmon would then ask the OS, which refuses.
			AltAddrs: []net.Addr{},
		}
		for _, a := range i.Addrs {
			p, err := netip.ParsePrefix(a)
			if err != nil {
				continue
			}
			ni.AltAddrs = append(ni.AltAddrs, &net.IPNet{
				IP:   p.Addr().AsSlice(),
				Mask: net.CIDRMask(p.Bits(), p.Addr().BitLen()),
			})
		}
		out = append(out, ni)
	}
	return out, nil
}
