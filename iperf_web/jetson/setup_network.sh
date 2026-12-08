#!/bin/bash
# Network setup of the Jetson's cable interface (NetworkManager connection "direct").
# Every setting is saved and survives a reboot.
#
# By hand on the Jetson (same as before):
#   ./setup_network.sh [ip/prefix] [interface]
#       default: 192.168.1.100/24 (the LAN profile) on eth0 (or the first wired interface).
#       The management address 10.99.0.2/24 is always kept next to it.
#
# Used by the PC's setup_network.bat over SSH:
#   setup_network.sh --info                      print the current state (no sudo needed)
#   sudo setup_network.sh --apply --profile NAME --ip IP/P [--mgmt IP/P]
#        [--route NET/P,VIA]... [--time EPOCH] [--iface IF]
#       sets EXACTLY these addresses and routes on the interface; anything else
#       (e.g. left over from the previous profile) is removed. The MTU is not touched.

CON=direct
PC_IP="192.168.1.180"
MODE=manual
PROFILE=lan
IP=""
MGMT="10.99.0.2/24"
ROUTES=()
TIME=""
IFACE=""
ARGS=("$@")

POSITIONAL=()
while [ $# -gt 0 ]; do
    case "$1" in
        --info)    MODE=info ;;
        --apply)   MODE=apply ;;
        --profile) PROFILE="$2"; shift ;;
        --ip)      IP="$2"; shift ;;
        --mgmt)    MGMT="$2"; shift ;;
        --route)   ROUTES+=("$2"); shift ;;
        --time)    TIME="$2"; shift ;;
        --iface)   IFACE="$2"; shift ;;
        -h|--help) sed -n '2,16p' "$0"; exit 0 ;;
        --*)       echo "ERROR unknown option $1"; exit 2 ;;
        *)         POSITIONAL+=("$1") ;;
    esac
    shift
done
if [ "$MODE" = manual ]; then
    IP="${POSITIONAL[0]:-192.168.1.100/24}"
    [ -n "${POSITIONAL[1]:-}" ] && IFACE="${POSITIONAL[1]}"
fi

SUDO=""
[ "$(id -u)" -ne 0 ] && SUDO=sudo
OWNER="${SUDO_USER:-$(id -un)}"
OWNER_HOME=$(getent passwd "$OWNER" | cut -d: -f6)
STATE_FILE="$OWNER_HOME/.network_profile"

if ! command -v nmcli >/dev/null 2>&1; then
    echo "ERROR nmcli was not found. Set the IP manually: sudo ip addr add ${IP:-192.168.1.100/24} dev eth0"
    exit 1
fi

if [ -z "$IFACE" ]; then
    DEVICES=$(nmcli -t -f DEVICE,TYPE device | awk -F: '$2=="ethernet"{print $1}')
    if echo "$DEVICES" | grep -qx eth0; then
        IFACE=eth0
    else
        # skip the USB gadget interfaces the Jetson uses for its USB cable
        IFACE=$(echo "$DEVICES" | grep -Ev '^(rndis|usb|l4t)' | head -n1)
    fi
fi
if [ -z "$IFACE" ]; then
    echo "ERROR no wired (ethernet) interface was found. Wired devices:"
    nmcli device
    exit 1
fi

# ------------------------------------------------------------------ info
if [ "$MODE" = info ]; then
    echo "INFO iface $IFACE"
    echo "INFO link $(cat /sys/class/net/$IFACE/operstate 2>/dev/null)"
    echo "INFO speed $(cat /sys/class/net/$IFACE/speed 2>/dev/null)"
    ip -4 -o addr show dev "$IFACE" | awk '{print "INFO addr " $4}'
    ip -4 route show dev "$IFACE" | grep ' via ' | awk '{print "INFO route " $1 "," $3}'
    ip -4 route show default | awk '{print "INFO default " $3 "," $5}'
    ip -4 -o addr show | awk -v i="$IFACE" '$2!=i && $2!="lo" {print "INFO other " $2 "," $4}'
    if nmcli -t -f NAME con show | grep -qx "$CON"; then
        echo "INFO saved_addresses $(nmcli -g ipv4.addresses con show $CON)"
        echo "INFO saved_routes $(nmcli -g ipv4.routes con show $CON)"
    else
        echo "INFO saved_addresses none"
    fi
    if [ -f "$STATE_FILE" ]; then
        sed 's/^/INFO state_/; s/=/ /' "$STATE_FILE"
    fi
    echo "INFO clock $(date -u +%s)"
    for t in iperf_web:Desktop/iperf_gui/jetson_web video_stream:video_stream; do
        m="$OWNER_HOME/${t#*:}/.deployed_version"
        if [ -f "$m" ]; then
            echo "INFO version_${t%%:*} $(grep '^version=' "$m" | cut -d= -f2) ($(grep '^commit=' "$m" | cut -d= -f2))"
        fi
    done
    echo "INFO hostname $(hostname)"
    exit 0
fi

# ------------------------------------------------------------------ apply
# The output is also written to ~/.setup_network_apply.log; the PC copies it into its own log.
# The exit code is written to ~/.setup_network_apply.rc when the apply is finished.
APPLY_LOG="$OWNER_HOME/.setup_network_apply.log"
RC_FILE="$OWNER_HOME/.setup_network_apply.rc"
do_apply() {
    if [ -z "$IP" ]; then echo "ERROR --ip is required"; exit 2; fi

    if [ -n "$TIME" ]; then
        if $SUDO date -u -s "@$TIME" >/dev/null; then
            echo "OK clock set to $(date -u '+%Y-%m-%d %H:%M:%S') UTC"
        else
            echo "WARN could not set the clock"
        fi
    fi

    ADDRS="$MGMT,$IP"
    NM_ROUTES=""
    for r in "${ROUTES[@]}"; do
        NM_ROUTES="${NM_ROUTES:+$NM_ROUTES, }${r%%,*} ${r#*,}"
    done

    echo "Interface : $IFACE"
    echo "Profile   : $PROFILE"
    echo "Addresses : $MGMT (management), $IP"
    echo "Routes    : ${NM_ROUTES:-none}"

    SETTINGS=(connection.interface-name "$IFACE" ipv4.method manual ipv4.addresses "$ADDRS"
              ipv4.gateway "" ipv4.routes "$NM_ROUTES" ipv4.never-default yes ipv6.method ignore
              connection.autoconnect yes connection.autoconnect-priority 10)
    if nmcli -t -f NAME con show | grep -qx "$CON"; then
        $SUDO nmcli con mod "$CON" "${SETTINGS[@]}" || { echo "ERROR nmcli con mod failed"; exit 1; }
    else
        $SUDO nmcli con add type ethernet ifname "$IFACE" con-name "$CON" "${SETTINGS[@]}" >/dev/null \
            || { echo "ERROR nmcli con add failed"; exit 1; }
    fi

    # Apply without taking the link down when possible (keeps the SSH session that runs this).
    ACTIVE=$(nmcli -g GENERAL.CONNECTION device show "$IFACE" 2>/dev/null)
    if [ "$ACTIVE" = "$CON" ] && $SUDO nmcli device reapply "$IFACE" >/dev/null 2>&1; then
        :
    elif ! $SUDO nmcli con up "$CON" >/dev/null; then
        echo "WARN the settings are saved, but could not be applied now (is the cable connected?)"
    fi
    sleep 1

    # Check that the interface has exactly the wanted addresses.
    WANT=$(echo "$ADDRS" | tr ',' '\n' | sort)
    HAVE=$(ip -4 -o addr show dev "$IFACE" | awk '{print $4}' | sort)
    if [ "$WANT" = "$HAVE" ]; then
        echo "OK addresses: $(echo $HAVE)"
    else
        echo "ERROR addresses are '$(echo $HAVE)', expected '$(echo $WANT)'"
        exit 1
    fi
    for r in "${ROUTES[@]}"; do
        if ip -4 route show "${r%%,*}" | grep -q "via ${r#*,}"; then
            echo "OK route ${r%%,*} via ${r#*,}"
        else
            echo "ERROR route ${r%%,*} via ${r#*,} is missing"
            exit 1
        fi
    done

    {
        echo "profile=$PROFILE"
        echo "applied=$(date -u +%s)"
        echo "ip=$IP"
        echo "mgmt=$MGMT"
        echo "routes=$NM_ROUTES"
    } > "$STATE_FILE"
    chown "$OWNER" "$STATE_FILE" 2>/dev/null
    echo "APPLIED $PROFILE"

    if [ "$MODE" = manual ]; then
        echo
        echo "Checking the Windows PC ($PC_IP) ..."
        if ping -c 2 -W 1 "$PC_IP" >/dev/null 2>&1; then
            echo "OK - the PC answers."
        else
            echo "No answer from $PC_IP. Either the PC's IP is not set yet (run setup_network.bat"
            echo "on the PC), or Windows blocks ping. The test may still work - try it."
        fi
    fi
}

# If the link restarts during the apply (the eqos driver does so e.g. when the MTU or the connection
# changes), the SSH session that runs this is cut. So as root (from the PC: sudo over SSH) the work runs in its own session and finishes anyway;
# this part only shows its output. After a cut, the PC reconnects and reads $RC_FILE.
# Without root, sudo has to ask for the password here, so the work stays in the foreground.
if [ "$(id -u)" -eq 0 ] && [ -z "${SETUP_NETWORK_DETACHED:-}" ]; then
    rm -f "$RC_FILE"
    : > "$APPLY_LOG"
    SETUP_NETWORK_DETACHED=1 setsid nohup bash "$0" "${ARGS[@]}" </dev/null >/dev/null 2>&1 &
    tail -n +1 -f "$APPLY_LOG" 2>/dev/null &
    TAIL=$!
    for _ in $(seq 1 180); do [ -f "$RC_FILE" ] && break; sleep 0.5; done
    sleep 0.3
    kill "$TAIL" 2>/dev/null
    if [ ! -f "$RC_FILE" ]; then echo "ERROR no result after 90 s (see $APPLY_LOG)"; exit 1; fi
    exit "$(cat "$RC_FILE")"
fi

if [ -n "${SETUP_NETWORK_DETACHED:-}" ]; then
    ( do_apply ) > "$APPLY_LOG" 2>&1 < /dev/null
    RC=$?
else
    do_apply 2>&1 | tee "$APPLY_LOG"
    RC=${PIPESTATUS[0]}
fi
echo "$RC" > "$RC_FILE.tmp" && mv -f "$RC_FILE.tmp" "$RC_FILE"
chown "$OWNER" "$APPLY_LOG" "$RC_FILE" 2>/dev/null
exit "$RC"
