#!/usr/bin/env bash
# Which processes started through adb survive a given event on the phone?
# Starts harmless dummies (a shell sleep loop, uid shell) by several launch methods, fires one
# trigger, and prints the process table before and after. Writes nothing on either machine.
#
#   SERIAL=<serial> scripts/probe_adbd_survival.sh launch            # start the dummies
#   SERIAL=<serial> scripts/probe_adbd_survival.sh snapshot
#   SERIAL=<serial> scripts/probe_adbd_survival.sh trigger NAME ADB-ARGS...   # e.g. shell svc usb setFunctions mtp
#   SERIAL=<serial> scripts/probe_adbd_survival.sh control-start|control-check|shizuku-start
#   SERIAL=<serial> scripts/probe_adbd_survival.sh kill              # remove the dummies
set -u
S=${SERIAL:?set SERIAL to the adb serial}
SETTLE=${SETTLE:-8}

dev() { adb -s "$S" shell "$@"; }

# The dummies are launched over the legacy `shell:` service (adb shell -x), the one the app uses.
# The launching shell stays one second, as the app's does (it runs `pm grant` after the launch):
# a shell that exits at once takes the not-yet-detached child with it (seen with this script).
LOOP='while :; do sleep 7; done'
# Each launch is cut off after 15 s, like the app (SHELL_TIMEOUT_MS): nohup keeps the stream open.
run() { timeout 15 adb -s "$S" "$@" || echo "(stream still open or error, rc=$?)"; }
launch() {
    local io='</dev/null >/dev/null 2>&1' t='sleep 1; echo ok'
    run shell -x "sh -c '$LOOP' csd-plain $io & $t"
    run shell -x "nohup sh -c '$LOOP' csd-nohup $io & $t"
    run shell -x "setsid sh -c '$LOOP' csd-setsid $io & $t"
    run shell -x "(sh -c '$LOOP' csd-dfork $io &); $t"
    # exactly the form the app uses for the real helper
    run shell -x "(setsid sh -c '$LOOP' csd-applike $io &); $t"
    run shell -x "(setsid nohup sh -c 'trap \"\" HUP INT TERM; $LOOP' csd-combo $io &); $t"
    # try to leave adbd's cgroup first; the loop keeps running whether or not that worked
    run shell -x "(setsid sh -c 'for d in /sys/fs/cgroup /sys/fs/cgroup/system /sys/fs/cgroup/system/uid_2000 /sys/fs/cgroup/apps; do echo \$\$ >\$d/cgroup.procs; done; $LOOP' csd-cgmove $io &); $t"
    # other adb services that can start a process
    run exec-out "(setsid sh -c '$LOOP' csd-exec $io &); $t"
    run shell -tt "(setsid sh -c '$LOOP' csd-pty $io &); $t"
}

# name pid ppid pgrp sid cgroup(v2) selinux
snapshot() {
    dev 'ps -A -o PID,ARGS | awk '\''$NF=="adbd"||$2=="/apex/com.android.adbd/bin/adbd"||$2=="adbd"{print $1" adbd"} $2=="clipsync-helper"{print $1" helper"} $2=="shizuku_server"{print $1" shizuku"} $NF ~ /^csd-[a-z]+$/{print $1" "$NF}'\'' | while read p n; do
        st=$(sed "s/.*) //" /proc/$p/stat 2>/dev/null) || continue
        set -- $st
        printf "%-12s pid=%-6s ppid=%-6s pgrp=%-6s sid=%-6s cg=%s ctx=%s\n" "$n" "$p" "$2" "$3" "$4" "$(grep "^0::" /proc/$p/cgroup | cut -c4-)" "$(tr -d "\0" </proc/$p/attr/current)"
    done | sort'
}

# Control: Android's own Shell app is uid shell too, but zygote starts it, so it is not in adbd's
# cgroup. Waking its content provider starts the process without showing anything.
control_start() {
    dev 'content query --uri content://com.android.shell.documents/root >/dev/null 2>&1
        P=$(pidof com.android.shell); echo "control: Shell app pid=$P $(grep ^0:: /proc/$P/cgroup)"'
}
control_check() { dev 'echo "control: Shell app pid now=$(pidof com.android.shell)"'; }

# Shizuku's own documented way to start its server over adb (13.6).
shizuku_start() {
    dev '$(dirname $(pm path moe.shizuku.privileged.api | cut -d: -f2))/lib/arm64/libshizuku.so' 2>&1 |
        grep -E "pid is|exit with|error|fail"
}

# trigger NAME adb-arguments...   (the arguments go to `adb -s $SERIAL`, nothing is re-parsed)
trigger() {
    local name=$1 t0
    shift
    echo "################ trigger: $name  (adb $*)"
    echo "--- before ($(dev date +%T))"
    snapshot
    t0=$(dev 'date "+%m-%d %H:%M:%S.000"')
    adb -s "$S" "$@" 2>&1 | sed 's/^/    /'
    sleep "$SETTLE"
    adb -s "$S" wait-for-device
    sleep 2
    echo "--- after ($(dev date +%T))"
    snapshot
    echo "--- init / libprocessgroup lines about adbd since the trigger"
    adb -s "$S" logcat -d -v time -T "$t0" 2>/dev/null |
        grep -E "(init|libprocessgroup).*(adbd|process cgroup uid 0|ctl\.(start|stop|restart))|Service 'adbd'" | cut -c1-220 | head -20
}

case ${1:-} in
    launch) launch ;;
    snapshot) snapshot ;;
    trigger) shift; trigger "$@" ;;
    control-start) control_start ;;
    control-check) control_check ;;
    shizuku-start) shizuku_start ;;
    kill) dev 'ps -A -o PID,ARGS | awk '\''$NF ~ /^csd-[a-z]+$/{print $1}'\'' | while read p; do kill $p; done'; echo killed ;;
    *) echo "usage: $0 launch|snapshot|trigger NAME ADB-ARGS...|control-start|control-check|shizuku-start|kill" >&2; exit 2 ;;
esac
