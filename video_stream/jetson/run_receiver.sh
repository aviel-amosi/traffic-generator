#!/bin/bash
# Video receiver with live stats. The PC sends with stream_video.bat.
#   ./run_receiver.sh                 # H.264, shown on the Jetson screen
#   ./run_receiver.sh --codec h265    # H.265 video
#   ./run_receiver.sh --sink fakesink # no screen: decode and count only
cd "$(dirname "$0")"
if ! command -v gst-launch-1.0 >/dev/null 2>&1; then
    echo "gst-launch-1.0 was not found. It comes with JetPack."
    exit 1
fi
exec python3 video_rx.py "$@"
