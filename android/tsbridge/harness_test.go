// A fake tailnet for testing the app on a real device without Tailscale: Tailscale's test
// control server and a relay on this machine's LAN address, plus a tailnet node that passes
// port 48765 on to a temporary hub. Nothing here talks to Tailscale or the real tailnet.
//
//	TSBRIDGE_HARNESS=192.168.1.32 TSBRIDGE_HUB=127.0.0.1:48999 \
//	  go test -run TestHarness -timeout 0 -tags "$(cat build_tags.txt)" -v
//
// It prints the control address to give the debug app (DebugTailnetActivity "control") and the
// admin address (loopback only) that switches the sign-in mode and expires keys.

package tsbridge

import (
	"context"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"tailscale.com/net/netns"
	"tailscale.com/tailcfg"
	"tailscale.com/tsnet"
	"tailscale.com/tstest/integration/testcontrol"
	"tailscale.com/types/logger"
)

const harnessKey = "tskey-auth-kHarness-0000notARealKey" // only this test server knows it

func TestHarness(t *testing.T) {
	lan, hub := os.Getenv("TSBRIDGE_HARNESS"), os.Getenv("TSBRIDGE_HUB")
	if lan == "" || hub == "" {
		t.Skip("set TSBRIDGE_HARNESS=<LAN ip> and TSBRIDGE_HUB=<host:port>")
	}
	netns.SetEnabled(false)
	c := &testcontrol.Server{
		DERPMap:          derpAndSTUN(t, lan),
		DNSConfig:        &tailcfg.DNSConfig{Proxied: true},
		MagicDNSDomain:   "tail-scale.ts.net",
		Logf:             logger.Discard,
		AllNodesSameUser: true,
		AllOnline:        true,
	}
	var holdSignIn atomic.Bool
	var hubIP string

	setExpiry := func(when time.Time) {
		for _, n := range c.AllNodes() {
			if len(n.Addresses) > 0 && n.Addresses[0].Addr().String() != hubIP {
				n.KeyExpiry = when
				c.UpdateNode(n)
			}
		}
	}

	ln, err := net.Listen("tcp", net.JoinHostPort(lan, "0"))
	if err != nil {
		t.Fatal(err)
	}
	web := httptest.NewUnstartedServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		// The "sign-in page": opening it signs the device in, as a user's account would.
		if r.Method == "GET" && strings.HasPrefix(r.URL.Path, "/auth/") {
			w.Header().Set("Content-Type", "text/html")
			if holdSignIn.Load() {
				fmt.Fprint(w, "<h1>Test sign-in page</h1><p>Held: close this page to test cancelling.</p>")
				return
			}
			setExpiry(time.Now().Add(180 * 24 * time.Hour))
			ok := c.CompleteAuth(r.URL.Path)
			fmt.Fprintf(w, "<h1>Test sign-in page</h1><p>Signed in: %v</p>", ok)
			t.Logf("sign-in page opened, completed=%v", ok)
			return
		}
		if r.URL.Path == "/favicon.ico" { // testcontrol panics on a browser's request for one
			http.NotFound(w, r)
			return
		}
		c.ServeHTTP(w, r)
	}))
	web.Listener.Close()
	web.Listener = ln
	web.Start()
	defer web.Close()
	c.HTTPTestServer = web

	peer := &tsnet.Server{Dir: t.TempDir(), Hostname: "temp-hub", ControlURL: web.URL, UserLogf: logger.Discard}
	defer peer.Close()
	ctx, cancel := context.WithTimeout(context.Background(), time.Minute)
	defer cancel()
	st, err := peer.Up(ctx)
	if err != nil {
		t.Fatal(err)
	}
	hubIP = st.TailscaleIPs[0].String()
	in, err := peer.Listen("tcp", ":48765")
	if err != nil {
		t.Fatal(err)
	}
	go func() {
		for {
			a, err := in.Accept()
			if err != nil {
				return
			}
			go func() {
				defer a.Close()
				b, err := net.Dial("tcp", hub)
				if err != nil {
					return
				}
				defer b.Close()
				done := make(chan struct{}, 2)
				go func() { io.Copy(b, a); done <- struct{}{} }()
				go func() { io.Copy(a, b); done <- struct{}{} }()
				<-done
			}()
		}
	}()

	quit := make(chan struct{})
	admin := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/browser":
			holdSignIn.Store(false)
			c.RequireAuth, c.RequireAuthKey = true, ""
		case "/hold":
			holdSignIn.Store(true)
			c.RequireAuth, c.RequireAuthKey = true, ""
		case "/key":
			c.RequireAuth, c.RequireAuthKey = false, harnessKey
		case "/open":
			c.RequireAuth, c.RequireAuthKey = false, ""
		case "/expire":
			setExpiry(time.Now().Add(-time.Minute))
		case "/nodes":
			for _, n := range c.AllNodes() {
				fmt.Fprintf(w, "%s %v expiry=%v\n", n.Name, n.Addresses[0].Addr(), n.KeyExpiry.Format(time.RFC3339))
			}
		case "/quit":
			close(quit)
		default:
			http.NotFound(w, r)
			return
		}
		fmt.Fprintln(w, "ok")
	}))
	defer admin.Close()

	fmt.Printf("HARNESS control=%s admin=%s hub=%s:48765\n", web.URL, admin.URL, hubIP)
	<-quit
}
