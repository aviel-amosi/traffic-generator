#!/bin/bash
# Video sender with live stats: the Jetson sends to the PC (pc_receiver.bat shows it).
#   ./run_sender.sh --file ~/video_stream/videos/clip.mp4          # a file, as is, in a loop
#   ./run_sender.sh --file clip.mp4 --mode encode --bitrate 2M     # re-encode, keyframe every second
#   ./run_sender.sh --source csi                                   # CSI camera
#   ./run_sender.sh --source usb --device /dev/video0              # USB camera
#   ./run_sender.sh --source test                                  # test pattern
#   ./run_sender.sh --help                                         # all options
cd "$(dirname "$0")"
if ! python3 -c "import gi; gi.require_version('Gst', '1.0')" 2>/dev/null; then
    echo "python3-gi (GStreamer for Python) was not found. It comes with JetPack."
    exit 1
fi
exec python3 video_tx.py "$@"
