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
# Each run is also written to logs/jetson_rx_<time>.csv (per second + summary); the PC's
# TrafficGenerator History copies them over SSH. --csv FILE chooses another file.
CSV=()
case " $* " in *" --csv "*) ;; *)
    mkdir -p logs
    ls -1 logs/jetson_rx_*.csv 2>/dev/null | sort -r | tail -n +101 | xargs -r rm -f
    CSV=(--csv "logs/jetson_rx_$(date +%Y-%m-%d_%H%M%S).csv") ;;
esac
exec python3 video_rx.py "${CSV[@]}" "$@"
