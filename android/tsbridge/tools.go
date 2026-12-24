//go:build tools

// Keeps gomobile's runtime in go.mod; this file is never built.
package tsbridge

import _ "golang.org/x/mobile/bind"
