#!/usr/bin/env bash
# Install the clipsync hub on the TV box (Debian 13). Run as root, from the bundle.
#
#   bash install.sh                     dry run: print what would be done (default)
#   bash install.sh --apply             do it
#   bash install.sh --uninstall         dry run of the removal
#   bash install.sh --uninstall --yes   remove what this script created
#
# --config FILE picks the hub config (default: relay.toml beside this script).
# It never touches mcpproxyd, Tailscale or any disk image. Its one firewall change is a
# single accept rule for the hub port from the tailnet (B35), after a backup of
# /etc/nftables.conf; --uninstall leaves that rule in place.
set -euo pipefail
umask 022
export LC_ALL=C

SRC=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
APP=/opt/clipsync
ETC=/etc/clipsync
UNIT=clipsync-relay.service
UNIT_PATH=/etc/systemd/system/$UNIT
DROPIN_DIR=/etc/systemd/system/$UNIT.d
DROPIN=$DROPIN_DIR/tailnet.conf
SVC_USER=clipsync
STATE=/var/lib/clipsync
MARK=.installed-by-clipsync
USER_MARK=$ETC/.created-user
PACKAGES=(python3-websockets python3-cryptography)

APPLY=0 UNINSTALL=0 YES=0 CONFIG=$SRC/relay.toml
while [ $# -gt 0 ]; do
    case $1 in
        --apply) APPLY=1 ;;
        --uninstall) UNINSTALL=1 ;;
        --yes) YES=1 ;;
        --config) CONFIG=${2:?--config needs a file}; shift ;;
        -h|--help) sed -n '2,10p' "${BASH_SOURCE[0]}"; exit 0 ;;
        *) echo "unknown option: $1" >&2; exit 2 ;;
    esac
    shift
done
die() { echo "ERROR: $*" >&2; exit 1; }

# --uninstall acts only with --yes; --apply is for installing.
if [ "$UNINSTALL" = 1 ]; then
    [ "$APPLY" = 0 ] || die "--apply does not go with --uninstall (use --uninstall --yes)"
    APPLY=$YES
fi

# In a dry run, a failed requirement is reported and the run goes on.
require_failed() {
    if [ "$APPLY" = 1 ]; then die "$*"; fi
    echo "WOULD REFUSE: $*"
}

run() {
    if [ "$APPLY" = 1 ]; then
        echo "+ $*"
        "$@"
    else
        echo "DRY RUN: $*"
    fi
}

if [ "$APPLY" = 1 ] && [ "$(id -u)" != 0 ]; then die "must run as root"; fi

# --- uninstall ---------------------------------------------------------------

remove_tree() {  # only a directory this script marked, with nothing mounted in it
    local dir=$1
    [ -e "$dir" ] || return 0
    if [ ! -e "$dir/$MARK" ]; then
        echo "leaving $dir: no install marker (not created by this script, or not readable)"
        return 0
    fi
    if findmnt -rn -o TARGET | grep -qE "^$dir(/|\$)"; then
        die "something is mounted at or under $dir; not removing it"
    fi
    run rm -rf --one-file-system -- "$dir"
}

if [ "$UNINSTALL" = 1 ]; then
    [ "$APPLY" = 1 ] || echo "== Dry run. Add --yes to really uninstall. =="
    if [ -e "$APP/$MARK" ]; then
        if [ -e "$UNIT_PATH" ]; then
            run systemctl disable --now "$UNIT"
            run rm -f -- "$UNIT_PATH" "$DROPIN"
            if [ -d "$DROPIN_DIR" ]; then run rmdir -- "$DROPIN_DIR"; fi
            run systemctl daemon-reload
        fi
    else
        echo "no install marker in $APP: leaving any $UNIT alone"
    fi
    # Read before $ETC (which holds the note) goes away.
    created_user=0
    if [ -e "$USER_MARK" ]; then created_user=1; fi
    remove_tree "$APP"
    remove_tree "$ETC"
    if [ "$created_user" = 1 ] && getent passwd "$SVC_USER" >/dev/null; then
        run userdel "$SVC_USER"
    else
        echo "leaving user $SVC_USER: no note that this script created it (or it is gone)"
    fi
    echo "Kept on purpose: the apt packages and $STATE (the service's state directory)."
    echo "Also kept: the firewall rule for the hub port in /etc/nftables.conf (remove it by hand;"
    echo "the backups are /etc/nftables.conf.clipsync-bak.*)."
    exit 0
fi

# --- checks (read-only) ------------------------------------------------------

[ "$APPLY" = 1 ] || echo "== Dry run. Nothing is changed. Add --apply to install. =="

for f in clipsync/daemon.py meshcore/node.py "$UNIT" wait_for_address.py nft_rule.py; do
    [ -f "$SRC/$f" ] || die "missing from the bundle: $SRC/$f"
done
[ -f "$CONFIG" ] || die "no hub config at $CONFIG (copy the filled relay.toml there)"

setting() { sed -n "s/^$1 *= *\"\{0,1\}\([^\"# ]*\)\"\{0,1\}.*/\1/p" "$CONFIG" | head -n 1; }
BIND=$(setting bind)
PORT=$(setting port)
[[ $BIND =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]] || die "bind in $CONFIG is not an IPv4 address"
[[ $PORT =~ ^[0-9]+$ ]] || die "port in $CONFIG is not a number"
[ "$BIND" != 0.0.0.0 ] || die "bind = 0.0.0.0 is refused: the token crosses ws:// in cleartext (B4)"
if grep -qE '^[[:space:]]*e2e_key' "$CONFIG"; then die "the hub config must not contain an e2e_key"; fi
if grep -qE '^[^#]*CHANGE-ME' "$CONFIG"; then require_failed "$CONFIG still has CHANGE-ME placeholders"; fi

python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' || require_failed "python3 >= 3.11 is needed"
if ! python3 -B "$SRC/wait_for_address.py" "$BIND" 0 2>/dev/null; then
    require_failed "$BIND is not an address of this machine (is Tailscale up?)"
fi

# The hub port (and clipsync's discovery port) must be free, or held by our own service.
command -v ss >/dev/null || die "ss is needed to check the ports"
own_pid=$(systemctl show -p MainPID --value "$UNIT" 2>/dev/null || true)
check_port() {  # check_port -t|-u PORT
    local line
    while IFS= read -r line; do
        [ -n "$line" ] || continue
        if [ -n "$own_pid" ] && [ "$own_pid" != 0 ] && [[ $line == *"pid=$own_pid,"* ]]; then continue; fi
        require_failed "port $2 is already in use by something else: $line"
    done < <(ss -H -ln -p "$1" "sport = :$2")
}
check_port -t "$PORT"
check_port -t 48766
check_port -u 48766

# Never adopt files that something else put there. ($ETC is not readable without root.)
for dir in "$APP" "$ETC"; do
    if [ -d "$dir" ] && [ ! -e "$dir/$MARK" ]; then
        require_failed "$dir exists and was not created by this script"
    fi
done
if [ -e "$UNIT_PATH" ] && [ ! -e "$APP/$MARK" ]; then
    require_failed "$UNIT_PATH exists and was not created by this script"
fi
echo "checks done (hub will listen on $BIND:$PORT)"

# --- firewall (B35) ----------------------------------------------------------

NFT_CONF=/etc/nftables.conf
WORK=
cleanup() {
    if [ -n "$WORK" ] && [ -d "$WORK" ]; then
        if findmnt -rn -o TARGET | grep -qE "^$WORK(/|\$)"; then
            echo "not removing $WORK: something is mounted there" >&2
        else
            rm -rf --one-file-system -- "$WORK"
        fi
    fi
}
trap cleanup EXIT

# The hub port is closed by a default-deny input chain unless a rule opens it for the tailnet.
# Adds   iifname "tailscale0" ip saddr 100.64.0.0/10 tcp dport PORT accept   to the input
# chain in /etc/nftables.conf (backup first, syntax-checked) and to the running ruleset with
# `nft add rule`. The file is never reloaded: it starts with `flush ruleset`, which would
# also remove the rules other programs added.
ensure_firewall_rule() {
    if ! command -v nft >/dev/null 2>&1 || [ ! -f "$NFT_CONF" ]; then
        echo "no $NFT_CONF (or no nft) here: no firewall rule to add"
        return 0
    fi
    WORK=$(mktemp -d /tmp/clipsync-install.XXXXXX)
    local verdict word family table chain
    verdict=$(python3 -B "$SRC/nft_rule.py" "$NFT_CONF" "$PORT" "$WORK/nftables.conf")
    read -r word family table chain <<<"$verdict"
    case $word in
        NODROP) echo "the input chain in $NFT_CONF does not drop by default: no firewall rule needed"; return 0 ;;
        NOCHAIN) require_failed "no input chain in $NFT_CONF: add an accept rule for tcp port $PORT by hand"; return 0 ;;
        PRESENT) echo "$NFT_CONF already has the tailnet rule for port $PORT" ;;
        ADD)
            if ! nft -c -f "$WORK/nftables.conf" 2>"$WORK/nft.err"; then
                require_failed "the edited firewall file does not pass 'nft -c': $(head -c 300 "$WORK/nft.err")"
                return 0
            fi
            local backup
            backup="$NFT_CONF.clipsync-bak.$(date +%Y%m%d-%H%M%S)"
            run cp -p -- "$NFT_CONF" "$backup"
            run install -m "$(stat -c %a "$NFT_CONF")" -o root -g root "$WORK/nftables.conf" "$NFT_CONF"
            echo "firewall file: tailnet rule for port $PORT added (backup $backup)" ;;
        *) die "unexpected answer from nft_rule.py: $verdict" ;;
    esac
    # The running ruleset: add the rule there too, without reloading anything else.
    if nft list chain "$family" "$table" "$chain" 2>/dev/null \
        | grep -Eq "iifname \"tailscale0\".*tcp dport (\{[^}]*\\b$PORT\\b|$PORT\\b)"; then
        echo "running ruleset already has the rule for port $PORT"
    else
        run nft add rule "$family" "$table" "$chain" iifname '"tailscale0"' ip saddr 100.64.0.0/10 tcp dport "$PORT" accept
    fi
}

# --- install -----------------------------------------------------------------

missing=()
for p in "${PACKAGES[@]}"; do
    status=$(dpkg-query -W -f='${Status}' "$p" 2>/dev/null || true)
    [[ $status == *"ok installed"* ]] || missing+=("$p")
done
if [ ${#missing[@]} -gt 0 ]; then
    run apt-get update
    run apt-get install -y --no-install-recommends "${missing[@]}"
else
    echo "packages already installed: ${PACKAGES[*]}"
fi

# The directories below belong to the group, so the user comes first.
new_user=0
if getent passwd "$SVC_USER" >/dev/null; then
    echo "user $SVC_USER already exists"
else
    run useradd --system --user-group --home-dir "$STATE" --shell /usr/sbin/nologin "$SVC_USER"
    new_user=1
fi

run install -d -o root -g "$SVC_USER" -m 0750 "$ETC"
run touch "$ETC/$MARK"
if [ "$new_user" = 1 ]; then run touch "$USER_MARK"; fi
run install -o root -g "$SVC_USER" -m 0640 "$CONFIG" "$ETC/relay.toml"

run install -d -o root -g root -m 0755 "$APP"
run touch "$APP/$MARK"
for pkg in clipsync meshcore; do
    run install -d -o root -g root -m 0755 "$APP/$pkg"
    run install -o root -g root -m 0644 "$SRC/$pkg"/*.py "$APP/$pkg/"
done
run install -o root -g root -m 0644 "$SRC/wait_for_address.py" "$APP/"

# B36: the shipped unit says After=/Wants=network-online.target. An empty After= or Wants=
# in a drop-in does NOT remove them (checked on the box, systemd 257: they stayed), so the
# installed copy of the unit is made without those two lines. The hub binds a tailnet
# address, which exists once tailscaled is up; network-online.target can hold the start
# back or fail it (B35).
unit_filter='/^\(After\|Wants\)=network-online\.target[[:space:]]*$/d'
if [ "$APPLY" = 1 ]; then
    echo "+ write $UNIT_PATH (the shipped unit without its network-online.target lines)"
    unit_tmp=$(mktemp)
    sed "$unit_filter" "$SRC/$UNIT" > "$unit_tmp"
    install -o root -g root -m 0644 "$unit_tmp" "$UNIT_PATH"
    rm -f "$unit_tmp"
else
    echo "DRY RUN: write $UNIT_PATH (the shipped unit without its network-online.target lines)"
fi
run install -d -o root -g root -m 0755 "$DROPIN_DIR"
# B33: wait for the tailnet address before binding to it.
dropin_text="[Unit]
After=tailscaled.service

[Service]
ExecStartPre=/usr/bin/python3 -B $APP/wait_for_address.py $BIND 60"
if [ "$APPLY" = 1 ]; then
    echo "+ write $DROPIN"
    printf '%s\n' "$dropin_text" > "$DROPIN"
else
    echo "DRY RUN: write $DROPIN with:"
    printf '%s\n' "$dropin_text" | sed 's/^/DRY RUN:     /'
fi

ensure_firewall_rule

run systemctl daemon-reload
# Clear an earlier start limit; fails harmlessly when there is nothing to clear.
run systemctl reset-failed "$UNIT" || true
run systemctl enable "$UNIT"
run systemctl restart "$UNIT"

# --- post-check --------------------------------------------------------------

if [ "$APPLY" != 1 ]; then
    echo "DRY RUN: post-check: service active, $BIND:$PORT is the only listener on port $PORT,"
    echo "DRY RUN:             no network-online.target in its ordering, no token in the journal,"
    echo "DRY RUN:             then the last 20 journal lines"
    exit 0
fi

fail=0
for _ in $(seq 1 90); do
    [ -n "$(ss -H -ltn "sport = :$PORT")" ] && break
    sleep 1
done
sleep 3  # a crash right after binding must not read as success
if systemctl is-active --quiet "$UNIT"; then echo "PASS service active"; else echo "FAIL service not active"; fail=1; fi
listeners=$(ss -H -ltn "sport = :$PORT" | awk '{print $4}')
if [ "$listeners" = "$BIND:$PORT" ]; then
    echo "PASS listening on $BIND:$PORT only"
else
    echo "FAIL listeners on port $PORT: ${listeners:-none}"; fail=1
fi
ordering=$(systemctl show -p After -p Wants "$UNIT")
if [[ $ordering == *network-online.target* ]]; then
    echo "FAIL the unit still depends on network-online.target"; fail=1
else
    echo "PASS the unit does not wait for network-online.target"
fi
tokens() {  # the group tokens, handed to grep through a pipe, never as arguments
    sed -n '/^\[\[serve_groups\]\]/,$ s/^token *= *"\([^"]*\)".*/\1/p' "$ETC/relay.toml"
}
log=$(journalctl -u "$UNIT" --no-pager)
if [ -z "$(tokens)" ]; then
    echo "FAIL could not read the group token to search the journal (journal not printed)"; fail=1
elif grep -qF -f <(tokens) <<<"$log"; then
    echo "FAIL a group token is in the journal (journal not printed)"; fail=1
else
    echo "PASS no group token in the journal"
    echo "--- last 20 journal lines"
    tail -n 20 <<<"$log"
fi
if [ "$fail" = 0 ]; then echo "INSTALL OK"; else echo "INSTALL FAILED (see above)"; fi
exit "$fail"
