// End-to-end tests against Tailscale's own test control server and DERP, all on loopback.
// Nothing here talks to Tailscale or to any real tailnet.

package tsbridge

import (
	"bufio"
	"context"
	"crypto/tls"
	"encoding/json"
	"net"
	"net/http"
	"net/http/httptest"
	"path/filepath"
	"strconv"
	"strings"
	"testing"
	"time"

	"tailscale.com/derp/derpserver"
	"tailscale.com/net/netns"
	"tailscale.com/net/stun/stuntest"
	"tailscale.com/tailcfg"
	"tailscale.com/tsnet"
	"tailscale.com/tstest/integration/testcontrol"
	"tailscale.com/types/key"
	"tailscale.com/types/logger"
	"tailscale.com/types/nettype"
)

// derpAndSTUN is a relay and a STUN server of our own at ip. (Tailscale's test helper for this
// pulls in packages that the app's build tags leave out.)
func derpAndSTUN(t testing.TB, ip string) *tailcfg.DERPMap {
	t.Helper()
	d := derpserver.New(key.NewNode(), logger.Discard)
	ln, err := net.Listen("tcp", net.JoinHostPort(ip, "0"))
	if err != nil {
		t.Fatal(err)
	}
	web := httptest.NewUnstartedServer(derpserver.Handler(d))
	web.Listener.Close()
	web.Listener = ln
	web.Config.TLSNextProto = map[string]func(*http.Server, *tls.Conn, http.Handler){}
	web.StartTLS()
	t.Cleanup(func() { web.CloseClientConnections(); web.Close(); d.Close() })
	stunAddr, stop := stuntest.ServeWithPacketListener(t, nettype.Std{})
	t.Cleanup(stop)
	return &tailcfg.DERPMap{Regions: map[tailcfg.DERPRegionID]*tailcfg.DERPRegion{1: {
		RegionID: 1, RegionCode: "test",
		Nodes: []*tailcfg.DERPNode{{
			Name: "t1", RegionID: 1, HostName: ip, IPv4: ip, IPv6: "none",
			STUNPort: stunAddr.Port, DERPPort: ln.Addr().(*net.TCPAddr).Port,
			InsecureForTests: true, STUNTestIP: ip,
		}},
	}}}
}

func control(t *testing.T, set func(*testcontrol.Server)) (string, *testcontrol.Server) {
	netns.SetEnabled(false)
	t.Cleanup(func() { netns.SetEnabled(true) })
	c := &testcontrol.Server{
		DERPMap:          derpAndSTUN(t, "127.0.0.1"),
		DNSConfig:        &tailcfg.DNSConfig{Proxied: true},
		MagicDNSDomain:   "tail-scale.ts.net",
		Logf:             logger.Discard,
		AllNodesSameUser: true,
		AllOnline:        true,
	}
	if set != nil {
		set(c)
	}
	c.HTTPTestServer = httptest.NewServer(c)
	t.Cleanup(c.HTTPTestServer.Close)
	return c.HTTPTestServer.URL, c
}

func status(n *Node) (s Status) {
	json.Unmarshal([]byte(n.Status()), &s)
	return s
}

func await(t *testing.T, n *Node, what string, ok func(Status) bool) Status {
	t.Helper()
	deadline := time.Now().Add(30 * time.Second)
	for {
		s := status(n)
		if ok(s) {
			return s
		}
		if time.Now().After(deadline) {
			s.AuthURL = "" // never print it, even a test one
			t.Fatalf("timed out waiting for %s: %+v", what, s)
		}
		time.Sleep(50 * time.Millisecond)
	}
}

func running(s Status) bool { return s.State == "Running" && s.IP != "" }

func start(t *testing.T, controlURL, name, authKey string) *Node {
	t.Helper()
	n, err := Start(t.TempDir(), name, authKey, controlURL, nil)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(n.Close)
	return n
}

// hubPeer is a second tailnet node that echoes lines back, standing in for the hub.
func hubPeer(t *testing.T, controlURL, authKey string) string {
	t.Helper()
	s := &tsnet.Server{
		Dir: filepath.Join(t.TempDir(), "hub"), Hostname: "hub", ControlURL: controlURL,
		AuthKey: authKey, UserLogf: logger.Discard,
	}
	t.Cleanup(func() { s.Close() })
	ctx, cancel := context.WithTimeout(context.Background(), 30*time.Second)
	defer cancel()
	st, err := s.Up(ctx)
	if err != nil {
		t.Fatal(err)
	}
	ln, err := s.Listen("tcp", ":48765")
	if err != nil {
		t.Fatal(err)
	}
	go func() {
		for {
			c, err := ln.Accept()
			if err != nil {
				return
			}
			go func() {
				defer c.Close()
				r := bufio.NewReader(c)
				for {
					line, err := r.ReadString('\n')
					if err != nil {
						return
					}
					c.Write([]byte("echo " + line))
				}
			}()
		}
	}()
	return net.JoinHostPort(st.TailscaleIPs[0].String(), "48765")
}

// roundTrip sends one line through the loopback port; "" means the port closed on us.
func roundTrip(t *testing.T, port int) string {
	t.Helper()
	c, err := net.DialTimeout("tcp", net.JoinHostPort("127.0.0.1", strconv.Itoa(port)), 5*time.Second)
	if err != nil {
		t.Fatal(err)
	}
	defer c.Close()
	c.SetDeadline(time.Now().Add(15 * time.Second))
	c.Write([]byte("hello\n"))
	line, _ := bufio.NewReader(c).ReadString('\n')
	return strings.TrimSpace(line)
}

func TestBrowserSignInThenForwardThenExpiry(t *testing.T) {
	url, c := control(t, func(c *testcontrol.Server) { c.RequireAuth = true })
	n := start(t, url, "clipsync-test", "")

	first := await(t, n, "a sign-in page", func(s Status) bool { return s.AuthURL != "" })
	if first.State != "NeedsLogin" {
		t.Fatalf("state %s", first.State)
	}
	// Not signed in: the loopback port closes at once instead of hanging.
	idle, err := n.Forward("100.64.0.9:48765")
	if err != nil {
		t.Fatal(err)
	}
	begun := time.Now()
	if got := roundTrip(t, idle); got != "" || time.Since(begun) > 3*time.Second {
		t.Fatalf("not signed in: got %q after %v", got, time.Since(begun))
	}
	if !c.CompleteAuth(first.AuthURL) {
		t.Fatal("the sign-in page was not completed")
	}
	await(t, n, "running", running)

	hub := signedInHub(t, url, c)
	port, err := n.Forward(hub)
	if err != nil {
		t.Fatal(err)
	}
	var got string
	for range 20 { // the peer appears in our netmap a moment after it joins
		if got = roundTrip(t, port); got != "" {
			break
		}
		time.Sleep(250 * time.Millisecond)
	}
	if got != "echo hello" {
		t.Fatalf("through the tailnet: got %q (%s)", got, status(n).DialError)
	}

	// The node key expires: the state says so, and the port closes again.
	expire(c, status(n).IP)
	await(t, n, "sign-in needed", func(s Status) bool { return s.State == "NeedsLogin" })
	if got := roundTrip(t, port); got != "" {
		t.Fatalf("expired node still forwards: %q", got)
	}
	// Signing in again works with the same node.
	if err := n.Login(); err != nil {
		t.Fatal(err)
	}
	again := await(t, n, "a second sign-in page", func(s Status) bool { return s.AuthURL != "" })
	// The test server copies the old expiry date to the new key; Tailscale gives a new one.
	expireAt(c, again.IP, time.Now().Add(time.Hour))
	if !c.CompleteAuth(again.AuthURL) {
		t.Fatal("second sign-in not completed")
	}
	back := await(t, n, "running again", running)
	if back.KeyExpiry <= time.Now().Unix() {
		t.Fatalf("key expiry after signing in again: %d", back.KeyExpiry)
	}
}

// signedInHub joins the hub on a control server that wants a browser sign-in.
func signedInHub(t *testing.T, url string, c *testcontrol.Server) string {
	t.Helper()
	c.RequireAuth = false
	defer func() { c.RequireAuth = true }()
	return hubPeer(t, url, "")
}

func expire(c *testcontrol.Server, ip string) { expireAt(c, ip, time.Now().Add(-time.Minute)) }

func expireAt(c *testcontrol.Server, ip string, when time.Time) {
	for _, node := range c.AllNodes() {
		if len(node.Addresses) > 0 && node.Addresses[0].Addr().String() == ip {
			node.KeyExpiry = when
			c.UpdateNode(node)
		}
	}
}

func TestAuthKey(t *testing.T) {
	url, _ := control(t, func(c *testcontrol.Server) { c.RequireAuthKey = "tskey-auth-test-good" })
	t.Run("good", func(t *testing.T) {
		await(t, start(t, url, "good", "tskey-auth-test-good"), "running", running)
	})
	t.Run("bad", func(t *testing.T) {
		n := start(t, url, "bad", "tskey-auth-test-wrong")
		s := await(t, n, "an error", func(s Status) bool { return s.Error != "" })
		if running(s) || strings.Contains(s.Error, "tskey-auth-test-wrong") {
			t.Fatalf("state %s, error %q", s.State, s.Error)
		}
		t.Logf("bad key reads as: state=%s error=%q", s.State, s.Error)
	})
}

func TestTargetThatIsNotAPeerIsRefused(t *testing.T) {
	url, _ := control(t, nil)
	n := start(t, url, "alone", "")
	await(t, n, "running", running)
	// A server on this machine, reachable by the host network but not a tailnet peer.
	ln, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	defer ln.Close()
	go func() {
		for {
			c, err := ln.Accept()
			if err != nil {
				return
			}
			c.Write([]byte("leaked\n"))
			c.Close()
		}
	}()
	port, err := n.Forward(ln.Addr().String())
	if err != nil {
		t.Fatal(err)
	}
	if got := roundTrip(t, port); got != "" {
		t.Fatalf("forwarded outside the tailnet: %q", got)
	}
}

func TestForwardAndCloseRules(t *testing.T) {
	url, _ := control(t, nil)
	n := start(t, url, "closing", "")
	if _, err := n.Forward("no-port"); err == nil {
		t.Fatal("a target without a port was accepted")
	}
	port, err := n.Forward("100.64.0.9:1")
	if err != nil {
		t.Fatal(err)
	}
	n.Close()
	n.Close()
	if c, err := net.DialTimeout("tcp", net.JoinHostPort("127.0.0.1", strconv.Itoa(port)), time.Second); err == nil {
		c.Close()
		t.Fatal("the loopback port survived Close")
	}
	if _, err := n.Forward("100.64.0.9:1"); err == nil {
		t.Fatal("Forward after Close")
	}
}

func TestParseInterfaces(t *testing.T) {
	got, err := parseInterfaces(`[{"name":"wlan0","index":3,"mtu":1500,"up":true,"multicast":true,
		"addrs":["192.168.1.6/24","fe80::1/64","junk"]},{"name":"dummy0","addrs":[]}]`)
	if err != nil || len(got) != 2 {
		t.Fatal(got, err)
	}
	addrs, err := got[0].Addrs()
	if err != nil || len(addrs) != 2 || addrs[0].String() != "192.168.1.6/24" || !got[0].IsUp() {
		t.Fatal(addrs, err)
	}
	if got[1].AltAddrs == nil || got[1].IsUp() {
		t.Fatal("an interface without addresses must not fall back to the OS")
	}
	if _, err := parseInterfaces("nope"); err == nil {
		t.Fatal("bad JSON accepted")
	}
}
