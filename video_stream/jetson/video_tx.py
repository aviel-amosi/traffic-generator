#!/usr/bin/env python3
"""Video sender for the Jetson, with live stats once per second.

Sends MPEG-TS inside RTP over UDP (port 5004) to the PC, the same format the PC
sends to the Jetson in the other direction. The PC shows it with
pc_receiver.bat, which counts lost / out-of-order packets.

Sources:
  --file PATH              a video file on the Jetson, played in a loop
                           --mode copy    send as is, no re-encoding (H.264/H.265 only)
                           --mode encode  decode + re-encode on the hardware encoder,
                                          keyframe every --gop seconds
  --source csi             CSI camera (nvarguscamerasrc), hardware-encoded
  --source usb             USB camera (v4l2src, --device /dev/video0)
  --source test            test pattern with a running clock (no camera or file needed)

Examples:
  ./run_sender.sh --file ~/video_stream/videos/clip.mp4
  ./run_sender.sh --file clip.mp4 --mode encode --bitrate 2M
  ./run_sender.sh --source csi --width 1920 --height 1080 --fps 30 --bitrate 8M
  ./run_sender.sh --source usb --device /dev/video1 --usb-format mjpeg
  ./run_sender.sh --source test --host 192.168.1.180

Needs JetPack (GStreamer + python3-gi). Stop with Ctrl+C: a summary is printed.
"""
import argparse
import os
import subprocess
import sys
import time

import gi

gi.require_version("Gst", "1.0")
gi.require_version("GstPbutils", "1.0")
from gi.repository import GLib, Gst, GstPbutils  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from video_rx import cpu_temp, cpu_times, default_iface, green, read_int, red, yellow  # noqa: E402

DEFAULT_PC = "192.168.1.180"


# ---------------------------------------------------------------- helpers
def parse_bitrate(text):
    """'800k' / '2M' / '2000000' -> bits per second."""
    t = text.strip().lower()
    mult = 1
    if t.endswith("k"):
        mult, t = 1000, t[:-1]
    elif t.endswith("m"):
        mult, t = 1000000, t[:-1]
    return int(float(t) * mult)


def default_host():
    """The PC that opened this SSH session, else the usual PC address."""
    client = os.environ.get("SSH_CLIENT", "").split()
    return client[0] if client else DEFAULT_PC


def probe_file(path):
    """Return (codec, width, height, fps) of the first video stream, or raise."""
    disc = GstPbutils.Discoverer.new(10 * Gst.SECOND)
    info = disc.discover_uri(Gst.filename_to_uri(path))
    streams = info.get_video_streams()
    if not streams:
        raise RuntimeError("no video stream in the file")
    v = streams[0]
    name = v.get_caps().get_structure(0).get_name()       # e.g. video/x-h264
    codec = {"video/x-h264": "h264", "video/x-h265": "h265"}.get(name, name)
    num, den = v.get_framerate_num(), v.get_framerate_denom()
    fps = num / float(den) if num and den else 0.0
    return codec, v.get_width(), v.get_height(), fps


def q(path):
    """Quote a file name for gst_parse_launch."""
    return '"%s"' % path.replace("\\", "\\\\").replace('"', '\\"')


def encoder(codec, bitrate, gop_frames):
    enc = "nvv4l2h265enc" if codec == "h265" else "nvv4l2h264enc"
    parse = "h265parse" if codec == "h265" else "h264parse"
    return ("%s bitrate=%d control-rate=1 iframeinterval=%d insert-sps-pps=true maxperf-enable=true "
            "! %s config-interval=-1" % (enc, bitrate, max(1, gop_frames), parse))


def build_pipeline(args):
    """Return (pipeline text, description, codec, nominal fps, is_file)."""
    gop = lambda fps: int(round(args.gop * (fps or 30)))
    if args.file:
        codec, w, h, fps = probe_file(args.file)
        what = "file %s (%s %dx%d %.2f fps)" % (os.path.basename(args.file), codec, w, h, fps)
        mode = args.mode
        if mode == "copy" and codec not in ("h264", "h265"):
            print(yellow("The video is %s: copy needs H.264/H.265. Switching to --mode encode." % codec))
            mode = "encode"
        if mode == "copy":
            parse = "h265parse" if codec == "h265" else "h264parse"
            caps = "video/x-%s,stream-format=byte-stream,alignment=au" % codec
            src = "filesrc location=%s ! parsebin ! %s config-interval=-1 ! %s" % (q(args.file), parse, caps)
            return src, what + ", sent as is", codec, fps, True
        out = args.codec
        src = ("filesrc location=%s ! decodebin ! nvvidconv ! video/x-raw(memory:NVMM),format=I420 ! %s"
               % (q(args.file), encoder(out, args.bitrate, gop(fps))))
        return src, what + ", re-encoded to %s %s" % (out, args.bitrate_text), out, fps, True

    w, h, fps, out = args.width, args.height, args.fps, args.codec
    enc = encoder(out, args.bitrate, gop(fps))
    if args.source == "csi":
        src = ("nvarguscamerasrc sensor-id=%d ! video/x-raw(memory:NVMM),width=%d,height=%d,framerate=%d/1,"
               "format=NV12 ! %s" % (args.sensor_id, w, h, fps, enc))
        what = "CSI camera %d" % args.sensor_id
    elif args.source == "usb":
        if args.usb_format == "mjpeg":
            cam = "image/jpeg,width=%d,height=%d,framerate=%d/1 ! jpegdec" % (w, h, fps)
        else:
            cam = "video/x-raw,width=%d,height=%d,framerate=%d/1" % (w, h, fps)
        src = ("v4l2src device=%s ! %s ! nvvidconv ! video/x-raw(memory:NVMM),format=I420 ! %s"
               % (args.device, cam, enc))
        what = "USB camera %s (%s)" % (args.device, args.usb_format)
    else:
        src = ("videotestsrc is-live=true pattern=smpte ! video/x-raw,width=%d,height=%d,framerate=%d/1,format=I420 "
               "! timeoverlay font-desc=\"Sans 48\" ! nvvidconv ! video/x-raw(memory:NVMM),format=I420 ! %s"
               % (w, h, fps, enc))
        what = "test pattern"
    what += " %dx%d@%d, %s %s" % (w, h, fps, out, args.bitrate_text)
    return src, what, out, float(fps), False


# ---------------------------------------------------------------- counters
class Counters:
    def __init__(self):
        self.pkts = self.bytes = self.frames = self.keys = 0

    def on_packet(self, pad, info):
        if info.type & Gst.PadProbeType.BUFFER_LIST:
            blist = info.get_buffer_list()
            for i in range(blist.length()):
                self.pkts += 1
                self.bytes += blist.get(i).get_size()
        else:
            self.pkts += 1
            self.bytes += info.get_buffer().get_size()
        return Gst.PadProbeReturn.OK

    def on_frame(self, pad, info):
        buf = info.get_buffer()
        self.frames += 1
        if not buf.has_flags(Gst.BufferFlags.DELTA_UNIT):
            self.keys += 1
        return Gst.PadProbeReturn.OK


HEADER = "time      out-Mbps  pkt/s  fps    keyfr  loops  eth-tx-Mbps  tx-drop  CPU   temp"


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter,
                                 epilog="\n".join(__doc__.split("\n")[2:]))
    ap.add_argument("--host", default=None, help="PC address (default: the PC this SSH session came from, "
                                                 "else %s)" % DEFAULT_PC)
    ap.add_argument("--port", type=int, default=5004, help="UDP port on the PC (5004)")
    ap.add_argument("--source", choices=["file", "csi", "usb", "test"], default=None)
    ap.add_argument("--file", help="video file on the Jetson")
    ap.add_argument("--mode", choices=["copy", "encode"], default="copy", help="file only (copy)")
    ap.add_argument("--codec", choices=["h264", "h265"], default="h264", help="codec when encoding (h264)")
    ap.add_argument("--bitrate", default="4M", help="when encoding, e.g. 800k, 4M (4M)")
    ap.add_argument("--gop", type=float, default=1.0, help="keyframe every N seconds when encoding (1)")
    ap.add_argument("--width", type=int, default=1280)
    ap.add_argument("--height", type=int, default=720)
    ap.add_argument("--fps", type=int, default=30)
    ap.add_argument("--sensor-id", type=int, default=0, help="CSI camera number (0)")
    ap.add_argument("--device", default="/dev/video0", help="USB camera device (/dev/video0)")
    ap.add_argument("--usb-format", choices=["raw", "mjpeg"], default="raw",
                    help="what the USB camera sends (raw); many cameras need mjpeg above 640x480")
    ap.add_argument("--dscp", type=int, default=-1, help="DSCP value for the packets, e.g. 46 (EF)")
    ap.add_argument("--once", action="store_true", help="play the file once instead of looping")
    ap.add_argument("--iface", default=None, help="network interface (auto: the 192.168.1.x one)")
    args = ap.parse_args()

    if args.source is None:
        args.source = "file" if args.file else "test"
    if args.source == "file":
        if not args.file:
            ap.error("--source file needs --file PATH")
        args.file = os.path.abspath(os.path.expanduser(args.file))
        if not os.path.isfile(args.file):
            print(red("File not found: %s" % args.file))
            return 1
    else:
        args.file = None
    if args.source == "usb" and not os.path.exists(args.device):
        cams = sorted(p for p in os.listdir("/dev") if p.startswith("video"))
        print(red("%s does not exist. Cameras found: %s" % (args.device, ", ".join(cams) or "none")))
        return 1
    try:
        args.bitrate_text = args.bitrate
        args.bitrate = parse_bitrate(args.bitrate)
    except ValueError:
        ap.error("bad --bitrate: %s" % args.bitrate)
    host = args.host or default_host()
    iface = args.iface or default_iface()

    Gst.init(None)
    try:
        src, what, codec, nominal_fps, is_file = build_pipeline(args)
    except (GLib.Error, RuntimeError) as e:
        print(red("Cannot read the video: %s" % e))
        return 1

    # 1328-byte RTP packets = 12 RTP header + 7 x 188 TS packets, like the PC sender.
    send = ("identity name=frames ! mpegtsmux alignment=7 ! rtpmp2tpay pt=33 mtu=1328 "
            "! udpsink name=sink host=%s port=%d qos-dscp=%d" % (host, args.port, args.dscp))
    if is_file:
        # A file is read in its own pipeline, paced to real time by the appsink, and
        # handed to the sending pipeline. Looping restarts only the reading side: the
        # RTP sequence numbers and the stream clock keep going, so the PC sees one
        # continuous stream (a seek through the TS muxer breaks its segments).
        read_text = src + " ! appsink name=out sync=true max-buffers=8 emit-signals=true"
        send_text = "appsrc name=in format=time is-live=false block=true max-bytes=4000000 ! " + send + " sync=false"
    else:
        read_text = None
        send_text = src + " ! " + send + " sync=true"
    try:
        pipe = Gst.parse_launch(send_text)
        if read_text:
            Gst.parse_launch(read_text)          # check it once; a fresh copy is built per pass
    except GLib.Error as e:
        print(red("Cannot build the pipeline: %s" % e))
        print(read_text or send_text)
        return 1

    cnt = Counters()
    pipe.get_by_name("sink").get_static_pad("sink").add_probe(
        Gst.PadProbeType.BUFFER | Gst.PadProbeType.BUFFER_LIST, cnt.on_packet)
    pipe.get_by_name("frames").get_static_pad("src").add_probe(Gst.PadProbeType.BUFFER, cnt.on_frame)

    loop = GLib.MainLoop()
    state = {"loops": 0, "error": None}

    def on_message(bus, msg):
        t = msg.type
        if t == Gst.MessageType.ERROR:
            err, dbg = msg.parse_error()
            state["error"] = "%s (%s)" % (err.message, msg.src.get_name())
            print(red("\nGStreamer error: " + state["error"]))
            if dbg:
                print(dbg.splitlines()[0][:200])
            loop.quit()
        elif t == Gst.MessageType.WARNING:
            w, _ = msg.parse_warning()
            print(yellow("GStreamer warning: %s" % w.message))
        elif t == Gst.MessageType.EOS:
            if rd["p"] is not None and bus is rd["p"].get_bus():
                state["loops"] += 1
                if args.once:
                    pipe.get_by_name("in").emit("end-of-stream")
                else:
                    GLib.idle_add(restart_reader)
            else:
                loop.quit()
        return True

    bus = pipe.get_bus()
    bus.add_signal_watch()
    bus.connect("message", on_message)

    rd = {"p": None}            # the current reading pipeline (files only)
    if is_file:
        appsrc = pipe.get_by_name("in")
        ts = {"offset": 0, "last": None, "dur": int(Gst.SECOND / (nominal_fps or 30)), "new_loop": False}

        def valid(t):
            return t != Gst.CLOCK_TIME_NONE

        def on_sample(sink):
            sample = sink.emit("pull-sample")
            if sample is None:
                return Gst.FlowReturn.EOS
            if appsrc.get_property("caps") is None:
                appsrc.set_property("caps", sample.get_caps())
            buf = sample.get_buffer().copy()
            t = buf.dts if valid(buf.dts) else buf.pts
            if valid(buf.duration) and buf.duration:
                ts["dur"] = buf.duration
            if ts["new_loop"] and valid(t) and ts["last"] is not None:
                # continue the timeline right after the last frame of the previous pass
                ts["offset"] = ts["last"] + ts["dur"] - t
                ts["new_loop"] = False
            if valid(buf.pts):
                buf.pts += ts["offset"]
            if valid(buf.dts):
                buf.dts += ts["offset"]
            if valid(t):
                ts["last"] = max(ts["last"] or 0, t + ts["offset"])
            return appsrc.emit("push-buffer", buf)

        def new_reader():
            r = Gst.parse_launch(read_text)
            r.get_by_name("out").connect("new-sample", on_sample)
            b = r.get_bus()
            b.add_signal_watch()
            b.connect("message", on_message)
            return r

        def stop_reader():
            if rd["p"] is not None:
                rd["p"].set_state(Gst.State.NULL)
                rd["p"].get_bus().remove_signal_watch()

        def restart_reader():
            # A new pipeline for every pass: a seek breaks the hardware encoder, and
            # decodebin/parsebin do not link their new pads again after a restart.
            ts["new_loop"] = True
            stop_reader()
            rd["p"] = new_reader()
            if rd["p"].set_state(Gst.State.PLAYING) == Gst.StateChangeReturn.FAILURE:
                print(red("Could not restart the file."))
                appsrc.emit("end-of-stream")
            return False

        rd["p"] = new_reader()

    for s in (2, 15, 1):      # SIGINT, SIGTERM, SIGHUP
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, s, lambda *a: (loop.quit(), False)[1])

    print("Sending %s" % what)
    print("  to rtp://%s:%d  (MPEG-TS in RTP)%s, interface %s" %
          (host, args.port, ", DSCP %d" % args.dscp if args.dscp >= 0 else "", iface))
    print("Start pc_receiver.bat on the PC to see the video. Ctrl+C to stop.\n")

    # Resolve the PC's MAC address first: while ARP is pending Linux keeps only 3
    # packets, so the first keyframe (with SPS/PPS) would be cut and the PC would
    # wait for the next one before showing anything.
    subprocess.call(["ping", "-c", "1", "-W", "1", host], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    if pipe.set_state(Gst.State.PLAYING) == Gst.StateChangeReturn.FAILURE or (
            rd["p"] is not None and rd["p"].set_state(Gst.State.PLAYING) == Gst.StateChangeReturn.FAILURE):
        print(red("The pipeline did not start (%s)." % ("cannot play the file" if is_file else
                                                         "camera busy or missing?")))
        for p in (rd["p"], pipe):
            if p is not None:
                p.set_state(Gst.State.NULL)
        return 1

    tx_path = "/sys/class/net/%s/statistics/" % iface
    prev = {"pkts": 0, "bytes": 0, "frames": 0, "keys": 0,
            "eth": read_int(tx_path + "tx_bytes"), "drop": read_int(tx_path + "tx_dropped"),
            "cpu": cpu_times()}
    totals = {"lines": 0, "fps_sum": 0.0, "fps_n": 0, "start": time.time()}

    def tick():
        p, b, f, k = cnt.pkts, cnt.bytes, cnt.frames, cnt.keys
        eth, drop, cpu = read_int(tx_path + "tx_bytes"), read_int(tx_path + "tx_dropped"), cpu_times()
        cpu_pct = None
        if cpu and prev["cpu"] and cpu[1] != prev["cpu"][1]:
            cpu_pct = 100.0 * (1 - (cpu[0] - prev["cpu"][0]) / float(cpu[1] - prev["cpu"][1]))
        eth_mbps = (eth - prev["eth"]) * 8 / 1e6 if eth is not None and prev["eth"] is not None else None
        drop_d = drop - prev["drop"] if drop is not None and prev["drop"] is not None else None
        fps = f - prev["frames"]
        temp = cpu_temp()
        if totals["lines"] % 20 == 0:
            print(HEADER)
        totals["lines"] += 1
        if p == prev["pkts"]:
            rate = red("NOT SENDING".ljust(15))
        else:
            rate = "%8.2f  %5d" % ((b - prev["bytes"]) * 8 / 1e6, p - prev["pkts"])
            totals["fps_sum"] += fps
            totals["fps_n"] += 1
        fps_txt = "%-5d" % fps
        if nominal_fps and p != prev["pkts"] and fps < nominal_fps * 0.8:
            fps_txt = yellow(fps_txt)
        print("%s  %s  %s  %-5d  %-5d  %-11s  %-7s  %s  %s" % (
            time.strftime("%H:%M:%S"), rate, fps_txt, k - prev["keys"], state["loops"],
            ("%.1f" % eth_mbps) if eth_mbps is not None else "n/a",
            (red("+%d" % drop_d) if drop_d else "+0") if drop_d is not None else "n/a",
            ("%3.0f%%" % cpu_pct) if cpu_pct is not None else " n/a",
            ("%4.1fC" % temp) if temp is not None else "n/a"), flush=True)
        prev.update(pkts=p, bytes=b, frames=f, keys=k, eth=eth, drop=drop, cpu=cpu)
        return True

    GLib.timeout_add(1000, tick)
    try:
        loop.run()
    except KeyboardInterrupt:
        pass
    if rd["p"] is not None:
        rd["p"].set_state(Gst.State.NULL)
    pipe.set_state(Gst.State.NULL)

    dur = time.time() - totals["start"]
    print("\n=== Summary (%.0f s) ===" % dur)
    print("Sent RTP:          %d packets, %.1f MB, average %.2f Mbps" %
          (cnt.pkts, cnt.bytes / 1e6, cnt.bytes * 8 / 1e6 / max(dur, 1)))
    print("Frames:            %d (%d keyframes)" % (cnt.frames, cnt.keys))
    if totals["fps_n"]:
        print("Average fps:       %.1f" % (totals["fps_sum"] / totals["fps_n"]))
    if is_file:
        print("File loops:        %d" % state["loops"])
    if state["error"]:
        print(red("Stopped by an error: %s" % state["error"]))
        return 1
    if cnt.frames == 0:
        hint = {"csi": "Is a CSI camera connected? ('No cameras available' above means none was found.)",
                "usb": "Does the camera support %dx%d@%d in %s? Try --usb-format mjpeg or a smaller size."
                       % (args.width, args.height, args.fps, args.usb_format)}.get(args.source, "")
        print(red("Nothing was sent: the source gave no video. " + hint))
        return 1
    print(green("Stopped."))
    return 0


if __name__ == "__main__":
    sys.exit(main())
