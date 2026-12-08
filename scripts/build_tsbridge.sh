#!/usr/bin/env bash
# Builds android/app/libs/tsbridge.aar (the embedded Tailscale node) with gomobile, arm64 only.
# Needs Go (the version in android/tsbridge/go.mod), ANDROID_HOME with accepted SDK licences,
# and network access the first time.
#
#   scripts/build_tsbridge.sh          # downloads into a temporary folder, removed afterwards
#   TSBRIDGE_TOOLS=/path/without/spaces scripts/build_tsbridge.sh   # keeps them for next time
#
# Downloads: Go modules from proxy.golang.org and, unless ANDROID_NDK_HOME is set, the Android
# NDK from Google through sdkmanager (about 2 GB unpacked).
set -euo pipefail

NDK_VERSION=28.2.13676358
repo=$(cd "$(dirname "$0")/.." && pwd)
: "${ANDROID_HOME:=$HOME/Android/Sdk}"

if [ -n "${TSBRIDGE_TOOLS:-}" ]; then
    tools=$TSBRIDGE_TOOLS
    mkdir -p "$tools"
else
    tools=$(mktemp -d /tmp/w11c-sandbox.XXXXXX)
    cleanup() {
        case "$tools" in
            /tmp/w11c-sandbox.*) findmnt "$tools" >/dev/null 2>&1 || rm -rf -- "$tools" ;;
        esac
    }
    trap cleanup EXIT
fi

export GOPATH="$tools/gopath" GOMODCACHE="$tools/gomod" GOCACHE="$tools/gocache"
export GOFLAGS=-modcacherw GOTELEMETRY=off XDG_CONFIG_HOME="$tools/xdg"
export GOBIN="$tools/bin"
export PATH="$GOBIN:$PATH"
export ANDROID_HOME

if [ -z "${ANDROID_NDK_HOME:-}" ]; then
    ANDROID_NDK_HOME="$tools/sdk/ndk/$NDK_VERSION"
    if [ ! -d "$ANDROID_NDK_HOME" ]; then
        mkdir -p "$tools/sdk"
        cp -r "$ANDROID_HOME/licenses" "$tools/sdk/"
        "$ANDROID_HOME/cmdline-tools/latest/bin/sdkmanager" --sdk_root="$tools/sdk" "ndk;$NDK_VERSION" </dev/null
    fi
fi
export ANDROID_NDK_HOME

cd "$repo/android/tsbridge"
# gomobile and gobind at the version go.mod names.
go install golang.org/x/mobile/cmd/gomobile golang.org/x/mobile/cmd/gobind
tags=$(cat build_tags.txt)
mkdir -p ../app/libs
gomobile bind -target=android/arm64 -androidapi 29 -javapkg=app.clipsync.tsnet \
    -tags "$tags" -trimpath -ldflags="-s -w" -o ../app/libs/tsbridge.aar .
rm -f ../app/libs/tsbridge-sources.jar
ls -l ../app/libs/tsbridge.aar
