#!/bin/bash
# Start the iperf3 web UI. Open http://<jetson-ip>:8080 from the Windows PC.
cd "$(dirname "$0")"
if ! command -v iperf3 >/dev/null 2>&1; then
    echo "iperf3 is not installed. Run: sudo apt install -y iperf3"
    exit 1
fi
exec python3 iperf_web.py "$@"
