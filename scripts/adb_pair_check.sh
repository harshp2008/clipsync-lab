#!/usr/bin/env bash
# Pairs the laptop's real `adb pair` (platform-tools) with a pairing server built from the
# Android app's own Kotlin pairing code (SPAKE2, TLS keying material, AES-GCM, framing).
# Success means our code speaks adb's pairing protocol. Nothing touches the phone or the
# user's adb server: adb runs with a throwaway home and its own server port.
#
#   scripts/adb_pair_check.sh            (from the repo root; needs adb, JDK, ANDROID_HOME)
set -euo pipefail
cd "$(dirname "$0")/.."
SB="$(mktemp -d /tmp/w11c-sandbox.XXXXXX)"
cleanup() {
    adb -P "${CLIPSYNC_ADB_SERVER_PORT:-5299}" kill-server >/dev/null 2>&1 || true
    if findmnt -T "$SB" >/dev/null; then rm -rf "$SB"; fi
}
trap cleanup EXIT
export ANDROID_HOME="${ANDROID_HOME:-$HOME/Android/Sdk}"
CLIPSYNC_ADB_SANDBOX="$SB" CLIPSYNC_ADB_SERVER_PORT="${CLIPSYNC_ADB_SERVER_PORT:-5299}" \
    ./android/gradlew -p android testDebugUnitTest --rerun-tasks \
    --tests 'app.clipsync.android.adb.PairingTest.realAdbPairClientPairsWithOurServer' -i 2>&1 |
    grep -E "adb pair said|adb pair \(wrong code\) said|PASSED|FAILED|SKIPPED|tests completed|BUILD"
