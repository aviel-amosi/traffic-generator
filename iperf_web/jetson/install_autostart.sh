#!/bin/bash
# Optional: start the web UI automatically every time the Jetson boots.
# Remove with: sudo systemctl disable --now iperf-web && sudo rm /etc/systemd/system/iperf-web.service

DIR="$(cd "$(dirname "$0")" && pwd)"
USER_NAME="$(id -un)"
UNIT=/etc/systemd/system/iperf-web.service

sudo tee "$UNIT" >/dev/null <<EOF
[Unit]
Description=iperf3 traffic generator web UI
After=network.target

[Service]
User=$USER_NAME
WorkingDirectory=$DIR
ExecStart=/usr/bin/python3 $DIR/iperf_web.py --port 8080
Restart=on-failure

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable --now iperf-web
sleep 1
systemctl --no-pager status iperf-web | head -n 5
echo
echo "Done. The page is at http://<jetson-ip>:8080 after every boot."
