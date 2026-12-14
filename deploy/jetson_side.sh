#!/bin/bash
# Runs ON the Jetson. deploy_jetson.ps1 copies it to ~/.deploy_tools/ and calls it over SSH.
# Not meant to be run by hand. Every path argument is relative to $HOME.
#
#   status   DIR FILE...                          -> version marker + md5 of each file
#   stage    TOOL                                 -> empty upload folder for TOOL
#   staged   TOOL FILE...                         -> md5 of the uploaded files
#   backup   TOOL DIR FILE...                     -> copy the current files to ~/.deploy_backups/TOOL/<n>_<version>
#   install  TOOL DIR VERSION COMMIT CHANGES FILE... -> move the uploaded files into DIR and write the marker
#   rollback TOOL DIR                             -> put back the newest backup (and delete it)
#   running                                       -> is iperf_web running, and how
#   restart  DIR                                  -> restart iperf_web (asks for the sudo password)

exec 2>&1
set -u

MARKER=.deployed_version
BACKUPS="$HOME/.deploy_backups"
STAGING="$HOME/.deploy_staging"
KEEP=5
PATTERN='[i]perf_web\.py'   # the [i] keeps pgrep/pkill from matching this script's own command line

show_marker() {   # DIR
    if [ -f "$1/$MARKER" ]; then sed 's/^/MARKER /' "$1/$MARKER"; else echo "MARKER none"; fi
}

show_md5() {      # DIR FILE...
    local d="$1"; shift
    local f
    for f in "$@"; do
        if [ -f "$d/$f" ]; then
            echo "MD5 $(md5sum < "$d/$f" | cut -d' ' -f1) $f"
        else
            echo "MISSING $f"
        fi
    done
}

marker_version() {  # DIR
    if [ -f "$1/$MARKER" ]; then sed -n 's/^version=//p' "$1/$MARKER" | head -n 1; fi
}

newest_backup() {   # TOOL
    ls "$BACKUPS/$1" 2>/dev/null | grep -E '^[0-9]+_' | sort -n | tail -n 1
}

action="${1:-}"; shift || true

case "$action" in
status)
    d="$HOME/$1"; shift
    show_marker "$d"
    show_md5 "$d" "$@"
    ;;

stage)
    rm -rf "$STAGING/$1" && mkdir -p "$STAGING/$1" && echo "OK"
    ;;

staged)
    t="$1"; shift
    show_md5 "$STAGING/$t" "$@"
    ;;

backup)
    t="$1"; d="$HOME/$2"; shift 2
    if [ ! -d "$d" ]; then echo "BACKUP none"; exit 0; fi
    mkdir -p "$BACKUPS/$t"
    last="$(newest_backup "$t")"; last="${last%%_*}"
    v="$(marker_version "$d")"; [ -n "$v" ] || v="unknown"
    b="$BACKUPS/$t/$(( ${last:-0} + 1 ))_$v"
    mkdir -p "$b"
    for f in "$@" "$MARKER"; do
        if [ -f "$d/$f" ]; then cp -p "$d/$f" "$b/" || { echo "ERROR backup $f"; exit 1; }; fi
    done
    # keep only the newest $KEEP backups
    ls "$BACKUPS/$t" | grep -E '^[0-9]+_' | sort -n | head -n -"$KEEP" | while read -r old; do
        rm -rf "${BACKUPS:?}/$t/$old"
    done
    echo "BACKUP $b"
    ;;

install)
    t="$1"; d="$HOME/$2"; v="$3"; c="$4"; ch="$5"; shift 5
    mkdir -p "$d"
    for f in "$@"; do
        cp "$STAGING/$t/$f" "$d/$f" || { echo "ERROR copy $f"; exit 1; }
        case "$f" in *.sh|*.py) chmod +x "$d/$f" ;; esac
    done
    printf 'version=%s\ncommit=%s\nchanges=%s\n' "$v" "$c" "$ch" > "$d/$MARKER"
    rm -rf "${STAGING:?}/$t"
    show_marker "$d"
    show_md5 "$d" "$@"
    ;;

rollback)
    t="$1"; d="$HOME/$2"
    name="$(newest_backup "$t")"
    if [ -z "$name" ]; then echo "ROLLBACK none"; exit 0; fi
    b="$BACKUPS/$t/$name"
    mkdir -p "$d"
    files=()
    for p in "$b"/* "$b"/.[!.]*; do
        [ -f "$p" ] || continue
        f="$(basename "$p")"
        cp -p "$p" "$d/$f" || { echo "ERROR restore $f"; exit 1; }
        [ "$f" = "$MARKER" ] || files+=("$f")
    done
    [ -f "$b/$MARKER" ] || rm -f "$d/$MARKER"
    rm -rf "$b"
    echo "ROLLBACK $name"
    show_marker "$d"
    show_md5 "$d" "${files[@]}"
    ;;

running)
    if systemctl is-active --quiet iperf-web 2>/dev/null; then
        echo "RUNNING service"
    elif pgrep -f "$PATTERN" >/dev/null; then
        echo "RUNNING manual"
    else
        echo "RUNNING no"
    fi
    ;;

restart)
    d="$HOME/$1"
    if systemctl is-active --quiet iperf-web 2>/dev/null; then
        sudo systemctl restart iperf-web && echo "RESTARTED as the iperf-web service"
        exit $?
    fi
    # No terminal (TrafficGenerator.exe): the password comes on stdin.
    if [ -t 0 ]; then sudo -v; else sudo -S -p '' -v; fi || { echo "ERROR sudo password was not accepted"; exit 1; }
    sudo -n pkill -f "$PATTERN"
    for i in 1 2 3 4 5; do pgrep -f "$PATTERN" >/dev/null || break; sleep 1; done
    cd "$d" || exit 1
    # Same as running 'sudo bash run_web.sh' in a terminal, but detached so it keeps running after SSH closes.
    sudo -n setsid nohup bash run_web.sh < /dev/null > /tmp/iperf_web.log 2>&1 &
    disown
    sleep 3
    if pgrep -f "$PATTERN" >/dev/null; then
        echo "RESTARTED in the background (output: /tmp/iperf_web.log on the Jetson)"
    else
        echo "ERROR iperf_web did not start. Last lines of /tmp/iperf_web.log:"
        tail -n 10 /tmp/iperf_web.log
        exit 1
    fi
    ;;

*)
    echo "ERROR unknown action '$action'"
    exit 1
    ;;
esac
