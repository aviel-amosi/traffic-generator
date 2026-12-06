#!/bin/bash
# Give the Jetson a static IP on the direct LAN cable to the Windows PC.
# Usage: ./setup_network.sh [ip/prefix] [interface]
#   default: 192.168.1.100/24 on eth0 (or the first wired interface)
# The setting is saved and survives a reboot.

IP="${1:-192.168.1.100/24}"
IFACE="${2:-}"
PC_IP="192.168.1.180"

if ! command -v nmcli >/dev/null 2>&1; then
    echo "nmcli was not found. Set the IP manually: sudo ip addr add $IP dev eth0"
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
    echo "No wired (ethernet) interface was found. Wired devices:"
    nmcli device
    exit 1
fi

echo "Interface : $IFACE"
echo "IP        : $IP"
sudo nmcli con delete direct >/dev/null 2>&1
sudo nmcli con add type ethernet ifname "$IFACE" con-name direct \
    ipv4.method manual ipv4.addresses "$IP" ipv6.method ignore \
    connection.autoconnect yes connection.autoconnect-priority 10 >/dev/null || exit 1
sudo nmcli con up direct || exit 1

echo
ip -4 addr show "$IFACE" | grep inet
echo
echo "Checking the Windows PC ($PC_IP) ..."
if ping -c 2 -W 1 "$PC_IP" >/dev/null 2>&1; then
    echo "OK - the PC answers."
else
    echo "No answer from $PC_IP. Either the PC's IP is not set yet (run setup_network.bat"
    echo "on the PC), or Windows blocks ping. The test may still work - try it."
fi
