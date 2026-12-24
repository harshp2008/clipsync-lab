#!/usr/bin/env bash
# End-to-end check of adding and removing devices on one machine (docs/design/easy-setup.md).
#
#   scripts/e2e_join.sh [PYTHON]
#
# Device A starts a throwaway group (clipsync setup --new-group). B and C each run
# 'clipsync join' and A approves their codes; a clip copied on A must appear on both. Then
# A revokes C: C stops and says why, A and B go on with a new key, and C can join again.
#
# Each device has its own Xvfb display, HOME, state dir and control socket under one
# mktemp -d /tmp/w11c-sandbox.XXXXXX, removed at the end. Nothing touches
# ~/.config/clipsync, the session D-Bus or a running clipsync. Exit 0 = passed.
set -euo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"
PY="${1:-$REPO/.venv-3.12/bin/python}"
SANDBOX="$(mktemp -d /tmp/w11c-sandbox.XXXXXX)"
PIDS=()
declare -A DISP PORT

cleanup() {
    # The daemons run under a subshell, so $! is not their pid: stop every process
    # whose command line names this sandbox (only this run's processes do).
    pkill -f -- "$SANDBOX/" 2>/dev/null || true
    for pid in "${PIDS[@]}"; do kill "$pid" 2>/dev/null || true; done
    sleep 0.5
    pkill -9 -f -- "$SANDBOX/" 2>/dev/null || true
    for pid in "${PIDS[@]}"; do kill -9 "$pid" 2>/dev/null || true; done
    if findmnt -R "$SANDBOX" >/dev/null 2>&1; then
        echo "e2e: something is mounted under $SANDBOX, not removing it" >&2
    else
        rm -rf "$SANDBOX"
    fi
}
trap cleanup EXIT

fail() {
    echo "e2e: FAILED: $1" >&2
    for log in "$SANDBOX"/*.log; do echo "--- $log" >&2; tail -n 20 "$log" >&2; done
    exit 1
}

free_display() {
    local n
    for n in $(seq 91 120); do
        if [ ! -e "/tmp/.X11-unix/X$n" ] && [ ! -e "/tmp/.X$n-lock" ]; then echo "$n"; return; fi
    done
    fail "no free X display"
}

# until_ok SECONDS COMMAND...: repeat a quiet command until it works.
until_ok() {
    local tries=$(($1 * 5)); shift
    for _ in $(seq "$tries"); do "$@" >/dev/null 2>&1 && return 0; sleep 0.2; done
    return 1
}

base=$((20000 + RANDOM % 5000))
for who in a b c; do
    PORT[$who]=$((base++))
    DISP[$who]=$(free_display)
    Xvfb ":${DISP[$who]}" -screen 0 640x480x24 -nolisten tcp >/dev/null 2>&1 & PIDS+=($!)
    until_ok 5 test -e "/tmp/.X11-unix/X${DISP[$who]}" || fail "Xvfb did not start"
    mkdir -p "$SANDBOX/$who/run" && chmod 700 "$SANDBOX/$who/run"
done

# Run a command as device $1.
as() {
    local who="$1"; shift
    local home="$SANDBOX/$who"
    env -i PATH="/usr/bin:/bin" HOME="$home" XDG_CONFIG_HOME="$home/config" \
        XDG_STATE_HOME="$home/state" XDG_RUNTIME_DIR="$home/run" DISPLAY=":${DISP[$who]}" \
        PYTHONPATH="$REPO" "$@"
}
clipsync() { local who="$1"; shift; as "$who" "$PY" -P -m clipsync.daemon "$@"; }
config() { echo "$SANDBOX/$1/config/clipsync/config.toml"; }
start_daemon() { clipsync "$1" --config "$(config "$1")" >>"$SANDBOX/$1.log" 2>&1 & PIDS+=($!); }
connected() { clipsync "$1" status | grep -q '"connected":true'; }

# join WHO [EXTRA]: one command on the new device, one approval on A.
join() {
    local who="$1" log="$SANDBOX/$1-join.log" code="" job; shift
    clipsync "$who" join --hub "127.0.0.1:${PORT[a]}" --no-tailscale --no-service \
        --id "device-$who" --port "${PORT[$who]}" --config "$(config "$who")" "$@" >"$log" 2>&1 &
    job=$!
    until_ok 10 grep -q 'Code: ' "$log" || fail "$who showed no code"
    code=$(grep -oE 'Code: [A-Z0-9]{4}-[A-Z0-9]{4}' "$log" | head -1 | cut -c7-)
    sleep 1  # the request reaches A's daemon
    clipsync a approve "$code" || fail "A could not approve $who"
    wait "$job" || fail "join of $who"
    grep 'Joined group' "$log" | sed 's/ Config:.*//'
}

shows() { [ "$(as "$1" xclip -selection clipboard -o 2>/dev/null)" = "$2" ]; }
copy() { printf '%s' "$2" | as "$1" xclip -selection clipboard >/dev/null 2>&1; }

echo "e2e: A starts a new group"
clipsync a setup --new-group e2e-throwaway --id device-a --bind 127.0.0.1 --port "${PORT[a]}" \
    --no-service --config "$(config a)" >"$SANDBOX/a-setup.log"
start_daemon a
until_ok 10 clipsync a status || fail "A's daemon does not answer"

echo "e2e: B and C join: one command and one approval each"
join b; start_daemon b
join c; start_daemon c
for who in b c; do until_ok 20 connected "$who" || fail "$who has no hub"; done

mark="e2e-join-$RANDOM-$RANDOM"
copy a "$mark"
for who in b c; do until_ok 10 shows "$who" "$mark" || fail "the clip did not reach $who"; done
echo "e2e: a clip copied on A arrived on B and C"
clipsync a devices
old_token=$(cat "$SANDBOX/b/config/clipsync/config.token")
old_key=$(cat "$SANDBOX/b/config/clipsync/config.key")

echo "e2e: A revokes C"
clipsync a revoke device-c --yes || fail "revoke"
removed() { [[ $(clipsync c devices 2>&1 || true) == *'was removed from the group'* ]]; }
until_ok 15 removed || fail "C does not know that it was removed"
clipsync c doctor --config "$(config c)" || true
new_state() { grep -q '"token"' "$SANDBOX/$1/state/meshcore/group.e2e-throwaway.json"; }
for who in a b; do until_ok 10 new_state "$who" || fail "$who has no new key"; done
sleep 1.5  # both restart their connections
until_ok 20 connected b || fail "B did not come back with the new key"
mark="e2e-after-$RANDOM-$RANDOM"
copy b "$mark"
until_ok 15 shows a "$mark" || fail "no sync between A and B with the new key"
if shows c "$mark"; then fail "the removed device still got a clip"; fi
echo "e2e: A and B sync with the new key, C gets nothing"

echo "e2e: C joins again"
pkill -f -- "$SANDBOX/c/" || true
join c --again; start_daemon c
until_ok 20 connected c || fail "C has no hub after joining again"
mark="e2e-again-$RANDOM-$RANDOM"
copy a "$mark"
until_ok 15 shows c "$mark" || fail "the clip did not reach C after joining again"
clipsync c doctor --config "$(config c)" || fail "doctor finds a problem on C"

# No secret in any output or log, old or new.
new_token=$(cat "$SANDBOX/c/config/clipsync/config.token")
new_key=$(cat "$SANDBOX/c/config/clipsync/config.key")
[ "$new_token" != "$old_token" ] && [ "$new_key" != "$old_key" ] || fail "the key did not change"
if grep -rqF -e "$old_token" -e "$old_key" -e "$new_token" -e "$new_key" "$SANDBOX"/*.log; then
    fail "a secret reached a log"
fi
echo "e2e: no token or key in any output or log"
echo "e2e: PASSED"
