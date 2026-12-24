#!/usr/bin/env bash
# End-to-end check of "add a device in one step" on one machine (docs/design/easy-setup.md).
#
#   scripts/e2e_join.sh [PYTHON]
#
# Device A starts a throwaway group (clipsync setup --new-group). Device B runs
# 'clipsync join', A runs 'clipsync approve CODE', B's daemon starts, and a clip copied on
# A's display must appear on B's. Each device has its own Xvfb display, HOME, state dir and
# control socket under one mktemp -d /tmp/w11c-sandbox.XXXXXX, removed at the end. Nothing
# touches ~/.config/clipsync, the session D-Bus or a running clipsync. Exit 0 = passed.
set -euo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"
PY="${1:-$REPO/.venv-3.12/bin/python}"
SANDBOX="$(mktemp -d /tmp/w11c-sandbox.XXXXXX)"
PIDS=()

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

free_display() {
    local n
    for n in $(seq 91 120); do
        if [ ! -e "/tmp/.X11-unix/X$n" ] && [ ! -e "/tmp/.X$n-lock" ]; then echo "$n"; return; fi
    done
    echo "e2e: no free X display" >&2; exit 1
}

PORT_A=$((20000 + RANDOM % 5000))
PORT_B=$((PORT_A + 1))
DISP_A=$(free_display); Xvfb ":$DISP_A" -screen 0 640x480x24 -nolisten tcp >/dev/null 2>&1 & PIDS+=($!)
sleep 0.3
DISP_B=$(free_display); Xvfb ":$DISP_B" -screen 0 640x480x24 -nolisten tcp >/dev/null 2>&1 & PIDS+=($!)
sleep 0.7

# Run a command as device $1 (a or b).
as() {
    local who="$1"; shift
    local home="$SANDBOX/$who" disp
    if [ "$who" = a ]; then disp=":$DISP_A"; else disp=":$DISP_B"; fi
    mkdir -p "$home/run" && chmod 700 "$home/run"
    env -i PATH="/usr/bin:/bin" HOME="$home" XDG_CONFIG_HOME="$home/config" \
        XDG_STATE_HOME="$home/state" XDG_RUNTIME_DIR="$home/run" DISPLAY="$disp" \
        PYTHONPATH="$REPO" "$@"
}

clipsync() { local who="$1"; shift; as "$who" "$PY" -P -m clipsync.daemon "$@"; }

echo "e2e: A starts a new group"
clipsync a setup --new-group e2e-throwaway --id device-a --bind 127.0.0.1 --port "$PORT_A" --no-service \
    --config "$SANDBOX/a/config/clipsync/config.toml"
clipsync a --config "$SANDBOX/a/config/clipsync/config.toml" >"$SANDBOX/a.log" 2>&1 & PIDS+=($!)
for _ in $(seq 50); do clipsync a status >/dev/null 2>&1 && break; sleep 0.2; done

echo "e2e: B joins (one command)"
clipsync b join --hub "127.0.0.1:$PORT_A" --no-tailscale --no-service --id device-b --port "$PORT_B" \
    --config "$SANDBOX/b/config/clipsync/config.toml" >"$SANDBOX/b-join.log" 2>&1 & JOIN=$!
CODE=""
for _ in $(seq 100); do
    CODE=$(grep -oE 'Code: [A-Z0-9]{4}-[A-Z0-9]{4}' "$SANDBOX/b-join.log" | head -1 | cut -c7- || true)
    [ -n "$CODE" ] && break; sleep 0.1
done
[ -n "$CODE" ] || { echo "e2e: B showed no code"; cat "$SANDBOX/b-join.log"; exit 1; }
sleep 1  # the request reaches A's daemon

echo "e2e: A approves (one approval)"
clipsync a approve "$CODE"
wait "$JOIN" || { echo "e2e: join failed"; cat "$SANDBOX/b-join.log"; exit 1; }
tail -1 "$SANDBOX/b-join.log"

clipsync b --config "$SANDBOX/b/config/clipsync/config.toml" >"$SANDBOX/b.log" 2>&1 & PIDS+=($!)
for _ in $(seq 100); do
    clipsync b status 2>/dev/null | grep -q '"connected":true' && break; sleep 0.2
done
clipsync b status | grep -q '"connected":true' || { echo "e2e: B has no hub"; tail -n 25 "$SANDBOX/b.log"; exit 1; }

MARK="e2e-join-$RANDOM-$RANDOM"
printf '%s' "$MARK" | as a xclip -selection clipboard
GOT=""
for _ in $(seq 50); do
    GOT=$(as b xclip -selection clipboard -o 2>/dev/null || true)
    [ "$GOT" = "$MARK" ] && break; sleep 0.2
done
[ "$GOT" = "$MARK" ] || { echo "e2e: the clip did not reach B"; tail -n 25 "$SANDBOX/a.log" "$SANDBOX/b.log"; exit 1; }
echo "e2e: a clip copied on A arrived on B"

echo "e2e: doctor on B"
clipsync b doctor --config "$SANDBOX/b/config/clipsync/config.toml" || true

# No secret in any output or log.
TOKEN_B=$(cat "$SANDBOX/b/config/clipsync/config.token")
KEY_B=$(cat "$SANDBOX/b/config/clipsync/config.key")
if grep -rqF -e "$TOKEN_B" -e "$KEY_B" "$SANDBOX"/*.log; then
    echo "e2e: a secret reached a log"; exit 1
fi
echo "e2e: no token or key in any output or log"
echo "e2e: PASSED"
