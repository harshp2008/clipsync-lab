//go:build !android

package tsbridge

// Only Android needs to be told; other systems report their own default route.
func setDefaultRoute(string) {}
