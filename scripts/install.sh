#!/usr/bin/env bash
# Set clipsync up on this Linux machine in one step (docs/design/easy-setup.md).
#
#   scripts/install.sh                 a laptop: install what is missing, then join a group
#   scripts/install.sh --relay         a headless box: join as the group's relay (system unit)
#   scripts/install.sh --new-group N   the first device of all: start group N here
#   scripts/install.sh --dry-run       say what would be done, change nothing
#
# Other options: --no-apt (never call apt), --no-join (install only), --hub HOST[:PORT]
# (passed to 'clipsync join'; repeatable). Anything after -- goes to 'clipsync join' as it is.
#
# Steps, each skipped when already done (run it again at any time):
#   1. Python 3.11 or newer
#   2. apt packages that are missing (sudo): python3-venv, python3-cryptography,
#      python3-websockets, and on a desktop xclip and wl-clipboard
#   3. a venv at ~/.local/share/clipsync/venv (it sees the apt packages; pip only if needed)
#   4. the command ~/.local/bin/clipsync, which runs this checkout
#   5. clipsync join (or setup --new-group): a code to approve on a device of the group,
#      then the config and the systemd unit
set -euo pipefail

REPO="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
DATA="${XDG_DATA_HOME:-$HOME/.local/share}/clipsync"
VENV="$DATA/venv"
BIN="$HOME/.local/bin"
WRAPPER="$BIN/clipsync"

DRY=0 APT=1 JOIN=1 RELAY=0 NEW_GROUP=""
JOIN_ARGS=()
while [ $# -gt 0 ]; do
    case $1 in
        --dry-run) DRY=1 ;;
        --no-apt) APT=0 ;;
        --no-join) JOIN=0 ;;
        --relay) RELAY=1 ;;
        --new-group) NEW_GROUP=${2:?--new-group needs a name}; shift ;;
        --hub) JOIN_ARGS+=(--hub "${2:?--hub needs HOST[:PORT]}"); shift ;;
        --) shift; JOIN_ARGS+=("$@"); break ;;
        -h|--help) sed -n '2,19p' "${BASH_SOURCE[0]}"; exit 0 ;;
        *) echo "unknown option: $1 (see --help)" >&2; exit 2 ;;
    esac
    shift
done

say() { printf '%s\n' "$*"; }
run() {
    if [ "$DRY" = 1 ]; then say "would run: $*"; else say "+ $*"; "$@"; fi
}

desktop=0
if [ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ] || \
   systemctl --user show-environment 2>/dev/null | grep -q '^\(DISPLAY\|WAYLAND_DISPLAY\)='; then
    desktop=1
fi
[ "$RELAY" = 1 ] && desktop=0

# 1. Python
PY=$(command -v python3 || true)
[ -n "$PY" ] || { say "Python 3 is missing: sudo apt install python3"; exit 1; }
if ! "$PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)'; then
    say "Python $("$PY" -V 2>&1) is too old: clipsync needs 3.11 or newer"; exit 1
fi
say "python: $("$PY" -V 2>&1)"

# 2. apt packages
want=(python3-venv python3-cryptography python3-websockets)
[ "$desktop" = 1 ] && want+=(xclip wl-clipboard)
missing=()
for pkg in "${want[@]}"; do
    dpkg-query -W -f='${Status}' "$pkg" 2>/dev/null | grep -q "install ok installed" || missing+=("$pkg")
done
if [ ${#missing[@]} -eq 0 ]; then
    say "packages: all there (${want[*]})"
elif [ "$APT" = 0 ]; then
    say "packages missing, not installed (--no-apt): ${missing[*]}"
else
    run sudo apt-get install -y "${missing[@]}"
fi

# 3. venv
if [ -x "$VENV/bin/python" ]; then
    say "venv: $VENV is there"
else
    run mkdir -p "$DATA"
    run "$PY" -m venv --system-site-packages "$VENV"
fi
if [ "$DRY" = 0 ] && ! "$VENV/bin/python" -c 'import cryptography, websockets' 2>/dev/null; then
    run "$VENV/bin/python" -m pip install --quiet "cryptography>=41" "websockets>=10.4"
fi

# 4. the command
wrapper_text="#!/bin/sh
# Written by scripts/install.sh: clipsync from $REPO
PYTHONPATH=\"$REPO\" exec \"$VENV/bin/python\" -P -m clipsync.cli \"\$@\""
if [ -f "$WRAPPER" ] && [ "$(cat "$WRAPPER")" = "$wrapper_text" ]; then
    say "command: $WRAPPER is there"
elif [ -e "$WRAPPER" ] && ! grep -q "Written by scripts/install.sh" "$WRAPPER" 2>/dev/null; then
    say "command: $WRAPPER exists and was not written by this script: leaving it"
elif [ "$DRY" = 1 ]; then
    say "would write $WRAPPER"
else
    mkdir -p "$BIN"
    printf '%s\n' "$wrapper_text" >"$WRAPPER"
    chmod 755 "$WRAPPER"
    say "command: wrote $WRAPPER"
fi
case ":$PATH:" in *":$BIN:"*) ;; *) say "note: $BIN is not on PATH; log in again or add it" ;; esac

# 5. join
[ "$JOIN" = 1 ] || { say "done (--no-join)"; exit 0; }
cs() { PYTHONPATH="$REPO" "$VENV/bin/python" -P -m clipsync.cli "$@"; }
[ "$DRY" = 1 ] && JOIN_ARGS+=(--dry-run)
if [ -n "$NEW_GROUP" ]; then
    [ "$DRY" = 1 ] && [ ! -x "$VENV/bin/python" ] && { say "would run: clipsync setup --new-group $NEW_GROUP"; exit 0; }
    cs setup --new-group "$NEW_GROUP" "${JOIN_ARGS[@]}"
    exit $?
fi
if [ "$RELAY" = 1 ]; then
    config="$HOME/.config/clipsync/relay.toml"
    if [ "$DRY" = 1 ] && [ ! -x "$VENV/bin/python" ]; then
        say "would run: clipsync join --relay --config $config, then deploy/box/install.sh --apply"
        exit 0
    fi
    cs join --relay --config "$config" "${JOIN_ARGS[@]}"
    [ "$DRY" = 1 ] && { say "would run: sudo bash $REPO/deploy/box/install.sh --apply --config $config"; exit 0; }
    run sudo bash "$REPO/deploy/box/install.sh" --apply --config "$config"
    exit $?
fi
if [ "$DRY" = 1 ] && [ ! -x "$VENV/bin/python" ]; then
    say "would run: clipsync join ${JOIN_ARGS[*]}"
    exit 0
fi
cs join "${JOIN_ARGS[@]}"
