// Package tsbridge is the small surface the Android app sees of an embedded Tailscale node
// (tsnet: userspace networking, no VpnService). gomobile turns it into app/libs/tsbridge.aar.
//
// It does three things: runs one node, reports its login state, and forwards a loopback port
// to one fixed address on the tailnet. Nothing here logs: the login URL and the auth key must
// never reach logcat.
package tsbridge

import (
	"context"
	"encoding/json"
	"errors"
	"io"
	"log"
	"net"
	"net/netip"
	"os"
	"path/filepath"
	"sync"
	"time"

	"tailscale.com/client/local"
	"tailscale.com/ipn"
	"tailscale.com/net/netmon"
	"tailscale.com/tsnet"
)

// Host is implemented by the app.
type Host interface {
	// InterfacesJSON lists the network interfaces: Android denies Go's own listing to apps.
	InterfacesJSON() string
	// DefaultInterface names the interface of Android's default network that is not a VPN,
	// or "" with no network. It is read before the node starts: a node told only afterwards
	// takes it for a network change, drops its sign-in request and retries 10 s later.
	DefaultInterface() string
	// Changed says that Status would now answer differently.
	Changed()
}

// Status is what Node.Status returns, as JSON.
type Status struct {
	State     string `json:"state"`     // NoState, NeedsLogin, NeedsMachineAuth, Starting, Running, Stopped
	AuthURL   string `json:"authUrl"`   // one-time sign-in page, while NeedsLogin
	KeyExpiry int64  `json:"keyExpiry"` // unix seconds; 0 when the node key does not expire
	IP        string `json:"ip"`        // our tailnet IPv4
	Name      string `json:"name"`      // our machine name as the tailnet knows it
	Error     string `json:"error"`     // last error the control server gave us
	DialError string `json:"dialError"` // why the last forwarded connection failed
}

const dialTimeout = 10 * time.Second

func init() {
	// Libraries under tsnet use the standard logger, which gomobile sends to logcat.
	log.SetOutput(io.Discard)
}

var (
	hostMu      sync.Mutex
	currentHost Host
)

// Node is one running embedded node.
type Node struct {
	server *tsnet.Server
	client *local.Client
	ctx    context.Context
	cancel context.CancelFunc
	host   Host

	mu        sync.Mutex
	state     ipn.State
	lastErr   string
	dialErr   string
	listeners []net.Listener
	conns     map[net.Conn]struct{}
	closed    bool
}

// Start brings the node up and returns at once; signing in, if needed, happens afterwards.
// dir holds the node's keys (app-private). authKey is used only when the node is not yet
// signed in. controlURL is empty for Tailscale itself (tests use a local control server).
func Start(dir, hostname, authKey, controlURL string, host Host) (*Node, error) {
	if dir == "" || hostname == "" {
		return nil, errors.New("tsbridge: dir and hostname are required")
	}
	if err := os.MkdirAll(dir, 0o700); err != nil {
		return nil, errors.New("tsbridge: cannot create the state folder")
	}
	if host != nil {
		prepareProcess(dir, host)
	}
	s := &tsnet.Server{
		Dir:        filepath.Join(dir, "node"),
		Hostname:   hostname,
		AuthKey:    authKey,
		ControlURL: controlURL,
		// Both default to printing, and one of the lines holds the sign-in URL.
		UserLogf: func(string, ...any) {},
		Logf:     nil,
	}
	if err := s.Start(); err != nil {
		s.Close()
		return nil, errors.New("tsbridge: start failed: " + err.Error())
	}
	client, err := s.LocalClient()
	if err != nil {
		s.Close()
		return nil, errors.New("tsbridge: no local client: " + err.Error())
	}
	ctx, cancel := context.WithCancel(context.Background())
	n := &Node{server: s, client: client, ctx: ctx, cancel: cancel, host: host, conns: map[net.Conn]struct{}{}}
	go n.watch()
	return n, nil
}

// prepareProcess does what a Go program gets from the OS and an Android app does not.
func prepareProcess(dir string, host Host) {
	hostMu.Lock()
	currentHost = host
	hostMu.Unlock()
	for _, name := range []string{"HOME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME"} {
		os.Setenv(name, dir)
	}
	netmon.RegisterInterfaceGetter(interfaces)
	setDefaultRoute(host.DefaultInterface())
}

func (n *Node) watch() {
	for n.ctx.Err() == nil {
		w, err := n.client.WatchIPNBus(n.ctx, ipn.NotifyInitialState)
		if err == nil {
			for {
				note, err := w.Next()
				if err != nil {
					break
				}
				n.noted(note)
			}
			w.Close()
		}
		select {
		case <-n.ctx.Done():
		case <-time.After(time.Second):
		}
	}
}

func (n *Node) noted(note ipn.Notify) {
	changed := note.BrowseToURL != nil || note.SelfChange != nil || note.LoginFinished != nil
	n.mu.Lock()
	if note.State != nil {
		n.state = *note.State
		if n.state == ipn.Running {
			n.lastErr = ""
		}
		changed = true
	}
	if note.ErrMessage != nil {
		n.lastErr = *note.ErrMessage
		changed = true
	}
	host, closed := n.host, n.closed
	n.mu.Unlock()
	if changed && host != nil && !closed {
		host.Changed()
	}
}

// Status describes the node now, as JSON (see the Status type).
func (n *Node) Status() string {
	n.mu.Lock()
	out := Status{State: n.state.String(), Error: n.lastErr, DialError: n.dialErr}
	closed := n.closed
	n.mu.Unlock()
	if !closed {
		ctx, cancel := context.WithTimeout(n.ctx, 3*time.Second)
		defer cancel()
		if st, err := n.client.StatusWithoutPeers(ctx); err == nil {
			out.State = st.BackendState
			out.AuthURL = st.AuthURL
			if self := st.Self; self != nil {
				out.Name = self.DNSName
				if self.KeyExpiry != nil {
					out.KeyExpiry = self.KeyExpiry.Unix()
				}
			}
			for _, ip := range st.TailscaleIPs {
				if ip.Is4() {
					out.IP = ip.String()
				}
			}
		}
	}
	b, _ := json.Marshal(out)
	return string(b)
}

// Login asks for a fresh sign-in page; it appears in Status as authUrl.
func (n *Node) Login() error {
	ctx, cancel := context.WithTimeout(n.ctx, 15*time.Second)
	defer cancel()
	n.setError("")
	if err := n.client.StartLoginInteractive(ctx); err != nil {
		return errors.New("tsbridge: " + err.Error())
	}
	return nil
}

// Logout removes this node's sign-in from the tailnet.
func (n *Node) Logout() error {
	ctx, cancel := context.WithTimeout(n.ctx, 10*time.Second)
	defer cancel()
	if err := n.client.Logout(ctx); err != nil {
		return errors.New("tsbridge: " + err.Error())
	}
	return nil
}

// NetworkChanged tells the node that Android's default network is now ifName ("" for none).
// Android gives no other notice, so without this the node notices only much later.
func (n *Node) NetworkChanged(ifName string) {
	setDefaultRoute(ifName)
	n.mu.Lock()
	closed := n.closed
	n.mu.Unlock()
	if closed {
		return
	}
	if mon, ok := n.server.Sys().NetMon.GetOK(); ok {
		mon.InjectEvent()
	}
}

// Forward listens on a new 127.0.0.1 port and carries every connection to target
// ("host:port") over the tailnet. It returns the port. Any app on the device can connect to
// it, so it reaches that one address only.
func (n *Node) Forward(target string) (int, error) {
	if _, _, err := net.SplitHostPort(target); err != nil {
		return 0, errors.New("tsbridge: target must be host:port")
	}
	ln, err := net.Listen("tcp4", "127.0.0.1:0")
	if err != nil {
		return 0, errors.New("tsbridge: cannot listen on loopback")
	}
	n.mu.Lock()
	if n.closed {
		n.mu.Unlock()
		ln.Close()
		return 0, errors.New("tsbridge: node is closed")
	}
	n.listeners = append(n.listeners, ln)
	n.mu.Unlock()
	go func() {
		for {
			c, err := ln.Accept()
			if err != nil {
				return
			}
			go n.carry(c, target)
		}
	}()
	return ln.Addr().(*net.TCPAddr).Port, nil
}

// carry closes the connection at once whenever it cannot go over the tailnet, so that the
// app's client moves on to its next address instead of waiting.
func (n *Node) carry(c net.Conn, target string) {
	defer c.Close()
	n.mu.Lock()
	running := n.state == ipn.Running && !n.closed
	n.mu.Unlock()
	if !running {
		n.setDialError("not signed in or not running")
		return
	}
	ctx, cancel := context.WithTimeout(n.ctx, dialTimeout)
	defer cancel()
	up, err := n.server.Dial(ctx, "tcp", target)
	if err != nil {
		n.setDialError(err.Error())
		return
	}
	defer up.Close()
	// tsnet dials an address that is not a tailnet peer over the phone's own network (which
	// may be the Tailscale app's VPN). That is not what this port is for.
	if !n.fromThisNode(up.LocalAddr()) {
		n.setDialError("the target is not a peer of this node")
		return
	}
	n.setDialError("")
	if !n.track(c, up) {
		return
	}
	defer n.untrack(c, up)
	done := make(chan struct{}, 2)
	pipe := func(dst, src net.Conn) {
		io.Copy(dst, src)
		done <- struct{}{}
	}
	go pipe(up, c)
	go pipe(c, up)
	<-done
}

func (n *Node) fromThisNode(a net.Addr) bool {
	ap, err := netip.ParseAddrPort(a.String())
	if err != nil {
		return false
	}
	v4, v6 := n.server.TailscaleIPs()
	got := ap.Addr().Unmap()
	return got == v4 || got == v6
}

func (n *Node) track(conns ...net.Conn) bool {
	n.mu.Lock()
	defer n.mu.Unlock()
	if n.closed {
		return false
	}
	for _, c := range conns {
		n.conns[c] = struct{}{}
	}
	return true
}

func (n *Node) untrack(conns ...net.Conn) {
	n.mu.Lock()
	defer n.mu.Unlock()
	for _, c := range conns {
		delete(n.conns, c)
	}
}

func (n *Node) setError(s string) {
	n.mu.Lock()
	n.lastErr = s
	n.mu.Unlock()
}

func (n *Node) setDialError(s string) {
	n.mu.Lock()
	n.dialErr = s
	n.mu.Unlock()
}

// Close stops the forwards and the node. Safe to call twice.
func (n *Node) Close() {
	n.mu.Lock()
	if n.closed {
		n.mu.Unlock()
		return
	}
	n.closed = true
	listeners, conns := n.listeners, n.conns
	n.listeners, n.conns = nil, map[net.Conn]struct{}{}
	n.mu.Unlock()
	for _, ln := range listeners {
		ln.Close()
	}
	for c := range conns {
		c.Close()
	}
	n.cancel()
	n.server.Close()
}
