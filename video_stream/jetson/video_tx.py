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
  ./run_sender.sh --file clip.mp4 --mode encode --scale 1280x720 --rate 15

For the Traffic Generator app (--events): the per-second values, the start of
every pass over the file and the summary are printed as "##TG {json}" lines, and
commands are read from stdin: "t <text>" is answered with this clock ("clock"),
"q" or the end of stdin stops the sender. The app uses the clock and the
timestamps to measure the delay and to keep its own copy of the file in step.
--watchdog N stops the sender when no command came for N seconds: when the link
drops, the SSH session's end may not reach the Jetson for many minutes. --ssrc N
sets the RTP stream id, so the app can tell this stream from any other on its port.

--pace-kbps N spreads the packets over time at no more than N kbit/s (counted with the
UDP/IP headers), instead of sending every frame as one burst at the line rate: a narrow
radio drops much of a burst, above all the large first keyframe of every pass over a file.
Give it more than the video's own rate (the app uses 1.5x); packets wait meanwhile, and
when more than 2 s are waiting new ones are dropped and counted (pace drops).

--encode-only OUT (a file with --mode encode) sends nothing: it encodes one pass of the
file with the same pipeline as a session would, as fast as it can, into OUT (raw H.264 /
H.265). The app shows that copy next to what arrived, so a difference comes from the link
and not from the encoder.

Needs JetPack (GStreamer + python3-gi). Stop with Ctrl+C: a summary is printed.
"""
import argparse
import json
import os
import subprocess
import sys
import threading
import time

import gi

gi.require_version("Gst", "1.0")
gi.require_version("GstPbutils", "1.0")
from gi.repository import GLib, Gst, GstPbutils  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from pacer import Pacer  # noqa: E402
from video_rx import CsvLog, cpu_temp, cpu_times, default_iface, green, read_int, red, yellow  # noqa: E402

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


# ---------------------------------------------------------------- --events
EVENTS = False
_emit_lock = threading.Lock()


def emit(kind, **values):
    """One '##TG {json}' line for the app (--events only)."""
    if not EVENTS:
        return
    values["type"] = kind
    with _emit_lock:
        sys.stdout.write("##TG " + json.dumps(values) + "\n")
        sys.stdout.flush()


def die(msg):
    """A fatal problem: the red line as before, and for the app an 'error' event."""
    print(red(msg))
    emit("error", text=msg)
    return 1


def mpeg_time(ns):
    """GStreamer time (ns) in the 90 kHz units of MPEG-TS."""
    return int(round(ns * 9 / 100000.0))


def first_pes_pts(data):
    """PTS (90 kHz, 33 bits) of the first video frame that starts in this RTP packet, or None."""
    if len(data) < 12 or data[0] >> 6 != 2:
        return None
    off = 12 + 4 * (data[0] & 0x0F)
    if data[0] & 0x10 and len(data) >= off + 4:
        off += 4 + 4 * int.from_bytes(data[off + 2:off + 4], "big")
    while off + 188 <= len(data):
        p = data[off:off + 188]
        off += 188
        if p[0] != 0x47 or not p[1] & 0x40:
            continue
        afc = (p[3] >> 4) & 3
        start = 4
        if afc & 2:
            start = 5 + p[4]
        if not afc & 1 or start + 14 > 188:
            continue
        if p[start] == 0 and p[start + 1] == 0 and p[start + 2] == 1 and 0xE0 <= p[start + 3] <= 0xEF \
                and p[start + 7] & 0x80:
            b = p[start + 9:start + 14]
            return ((b[0] >> 1) & 7) << 30 | b[1] << 22 | (b[2] >> 1) << 15 | b[3] << 7 | b[4] >> 1
    return None


def q(path):
    """Quote a file name for gst_parse_launch."""
    return '"%s"' % path.replace("\\", "\\\\").replace('"', '\\"')


def encoder(codec, bitrate, gop_frames, vbv_ms=0):
    enc = "nvv4l2h265enc" if codec == "h265" else "nvv4l2h264enc"
    parse = "h265parse" if codec == "h265" else "h264parse"
    # vbv-size bounds how far one frame may go above the average: the encoder's default (4 Mbit)
    # lets a keyframe hold seconds of video, sent as one burst that a narrow radio drops.
    vbv = " vbv-size=%d" % max(1000, bitrate * vbv_ms // 1000) if vbv_ms > 0 else ""
    return ("%s bitrate=%d control-rate=1 iframeinterval=%d insert-sps-pps=true maxperf-enable=true%s "
            "! %s config-interval=-1" % (enc, bitrate, max(1, gop_frames), vbv, parse))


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
        size = rate = note = ""
        if args.scale:
            size = ",width=%d,height=%d" % args.scale
            note += " %dx%d" % args.scale
        if args.rate:
            # videorate drops or repeats frames; the size is changed by nvvidconv
            rate = "videorate ! video/x-raw(ANY),framerate=%d/1 ! " % args.rate
            fps = float(args.rate)
            note += " %d fps" % args.rate
        src = ("filesrc location=%s ! decodebin ! %snvvidconv ! video/x-raw(memory:NVMM),format=I420%s ! %s"
               % (q(args.file), rate, size, encoder(out, args.bitrate, gop(fps), args.vbv_ms)))
        return src, what + ", re-encoded to %s %s%s" % (out, args.bitrate_text, note), out, fps, True

    w, h, fps, out = args.width, args.height, args.fps, args.codec
    enc = encoder(out, args.bitrate, gop(fps), args.vbv_ms)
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
        # --events: the muxer writes its own timestamps, shifted from GStreamer's by a constant
        # that is measured on the first frame: pes = mpeg_time(gst) + shift.
        self.shift = None
        self.first = None           # GStreamer time of the first frame
        self.stamp = None           # (GStreamer decode time, this clock) of the newest frame
        self.on_shift = None        # called once, when the shift is known

    def _seen(self, buf):
        if self.shift is None and EVENTS and self.first is not None:
            pts = first_pes_pts(buf.extract_dup(0, buf.get_size()))
            if pts is not None:
                self.shift = pts - mpeg_time(self.first)
                if self.on_shift:
                    self.on_shift()
        self.pkts += 1
        self.bytes += buf.get_size()

    def on_packet(self, pad, info):
        if info.type & Gst.PadProbeType.BUFFER_LIST:
            blist = info.get_buffer_list()
            for i in range(blist.length()):
                self._seen(blist.get(i))
        else:
            self._seen(info.get_buffer())
        return Gst.PadProbeReturn.OK

    def on_frame(self, pad, info):
        buf = info.get_buffer()
        self.frames += 1
        if not buf.has_flags(Gst.BufferFlags.DELTA_UNIT):
            self.keys += 1
        if EVENTS:
            none = Gst.CLOCK_TIME_NONE
            if self.first is None and (buf.pts != none or buf.dts != none):
                self.first = buf.pts if buf.pts != none else buf.dts
            t = buf.dts if buf.dts != none else buf.pts
            if t != none:
                self.stamp = (t, time.time())
        return Gst.PadProbeReturn.OK

    def pes(self, ns):
        """GStreamer time as the stream carries it (33 bits), or None before the first frame left."""
        return None if self.shift is None else (mpeg_time(ns) + self.shift) & 0x1FFFFFFFF


def encode_only(args, src, what, codec, fps):
    """One pass of the file, encoded as a session would encode it, into a file; nothing is sent."""
    if not args.file or args.mode != "encode" or "enc " not in src:
        return die("--encode-only needs --file and --mode encode")
    out = os.path.abspath(os.path.expanduser(args.encode_only))
    text = "%s ! video/x-%s,stream-format=byte-stream ! filesink location=%s sync=false" % (src, codec, q(out))
    try:
        pipe = Gst.parse_launch(text)
    except GLib.Error as e:
        return die("Cannot build the pipeline: %s" % e)
    t0 = time.time()
    print("Encoding %s into %s" % (what, out))
    if pipe.set_state(Gst.State.PLAYING) == Gst.StateChangeReturn.FAILURE:
        pipe.set_state(Gst.State.NULL)
        return die("The pipeline did not start (cannot play the file).")
    msg = pipe.get_bus().timed_pop_filtered(600 * Gst.SECOND, Gst.MessageType.EOS | Gst.MessageType.ERROR)
    pipe.set_state(Gst.State.NULL)
    if msg is None:
        return die("Encoding took more than 10 minutes: stopped.")
    if msg.type == Gst.MessageType.ERROR:
        err, _ = msg.parse_error()
        return die("GStreamer error: %s (%s)" % (err.message, msg.src.get_name()))
    size = os.path.getsize(out) if os.path.isfile(out) else 0
    if not size:
        return die("The encoder wrote nothing.")
    print(green("Done in %.1f s: %d bytes" % (time.time() - t0, size)))
    emit("encoded", file=out, bytes=size, codec=codec, fps=fps, seconds=round(time.time() - t0, 2))
    return 0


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
    ap.add_argument("--csv", default=None, help="also write the per-second values and the summary to this CSV file")
    ap.add_argument("--scale", default=None, help="file with --mode encode: picture size to send, e.g. 1280x720 "
                                                  "(default: as in the file)")
    ap.add_argument("--rate", type=int, default=0, help="file with --mode encode: frames per second to send "
                                                        "(default: as in the file)")
    ap.add_argument("--events", action="store_true", help="for the Traffic Generator app: '##TG {json}' lines, "
                                                          "commands on stdin (it must stay open)")
    ap.add_argument("--watchdog", type=float, default=0, help="with --events: stop when no command came on stdin "
                                                              "for this many seconds (the app sends one every 5 s)")
    ap.add_argument("--ssrc", type=int, default=-1, help="RTP stream id, 1..2147483647 (default: random)")
    ap.add_argument("--vbv-ms", type=int, default=0, help="with encoding: the largest a frame may be, as milliseconds "
                                                          "of the bitrate (e.g. 250). Smaller = smaller bursts on a keyframe; "
                                                          "0 = the encoder's default (4 Mbit)")
    ap.add_argument("--ts-per-packet", type=int, default=7, choices=range(1, 8), metavar="1..7",
                    help="MPEG-TS packets (188 bytes) in each RTP packet: 7 = 1328 bytes (default), 1 = 200 bytes. "
                         "Smaller packets pass links with a small MTU unsplit")
    ap.add_argument("--encode-only", default=None, metavar="OUT",
                    help="file with --mode encode: encode one pass into OUT (raw H.264/H.265) and send nothing")
    ap.add_argument("--pace-kbps", type=int, default=0, help="send at no more than this many kbit/s, spread evenly "
                                                             "instead of one burst per frame (default 0: no pacing)")
    args = ap.parse_args()
    global EVENTS
    EVENTS = args.events
    if args.scale:
        try:
            w, h = args.scale.lower().split("x")
            args.scale = (int(w), int(h))
            if not (16 <= args.scale[0] <= 4096 and 16 <= args.scale[1] <= 4096):
                raise ValueError
        except ValueError:
            ap.error("bad --scale: %s (example: 1280x720)" % args.scale)
    if args.rate and not 1 <= args.rate <= 120:
        ap.error("bad --rate: %d" % args.rate)
    if args.pace_kbps and not 50 <= args.pace_kbps <= 200000:
        ap.error("bad --pace-kbps: %d (50..200000)" % args.pace_kbps)

    if args.source is None:
        args.source = "file" if args.file else "test"
    if args.source == "file":
        if not args.file:
            ap.error("--source file needs --file PATH")
        args.file = os.path.abspath(os.path.expanduser(args.file))
        if not os.path.isfile(args.file):
            return die("File not found: %s" % args.file)
    else:
        args.file = None
    if args.source == "usb" and not os.path.exists(args.device):
        cams = sorted(p for p in os.listdir("/dev") if p.startswith("video"))
        return die("%s does not exist. Cameras found: %s" % (args.device, ", ".join(cams) or "none"))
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
        return die("Cannot read the video: %s" % e)
    if args.encode_only:
        return encode_only(args, src, what, codec, nominal_fps)

    # RTP packets of 12 RTP header + N x 188 TS packets: 1328 bytes with the default 7, like the PC sender.
    ssrc = " ssrc=%d" % args.ssrc if 0 < args.ssrc < 2 ** 31 else ""
    n_ts = args.ts_per_packet
    if args.pace_kbps:
        # the packets go to Python, which sends them evenly (pacer.py) instead of udpsink at once
        sink = "appsink name=sink emit-signals=true max-buffers=0 drop=false"
    else:
        sink = "udpsink name=sink host=%s port=%d qos-dscp=%d" % (host, args.port, args.dscp)
    send = ("identity name=frames ! mpegtsmux alignment=%d ! rtpmp2tpay pt=33 mtu=%d%s ! %s"
            % (n_ts, 12 + 188 * n_ts, ssrc, sink))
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
        die("Cannot build the pipeline: %s" % e)
        print(read_text or send_text)
        return 1

    cnt = Counters()
    pipe.get_by_name("sink").get_static_pad("sink").add_probe(
        Gst.PadProbeType.BUFFER | Gst.PadProbeType.BUFFER_LIST, cnt.on_packet)
    pipe.get_by_name("frames").get_static_pad("src").add_probe(Gst.PadProbeType.BUFFER, cnt.on_frame)
    pacer = None
    if args.pace_kbps:
        pacer = Pacer(host, args.port, args.pace_kbps, args.dscp, burst_bytes=2 * (40 + 188 * n_ts))

        def on_packet(sink):
            sample = sink.emit("pull-sample")
            if sample is None:
                return Gst.FlowReturn.EOS
            buf = sample.get_buffer()
            pacer.put(buf.extract_dup(0, buf.get_size()))
            return Gst.FlowReturn.OK

        pipe.get_by_name("sink").connect("new-sample", on_packet)

    loop = GLib.MainLoop()
    state = {"loops": 0, "error": None}

    def on_message(bus, msg):
        t = msg.type
        if t == Gst.MessageType.ERROR:
            err, dbg = msg.parse_error()
            state["error"] = "%s (%s)" % (err.message, msg.src.get_name())
            print(red("\nGStreamer error: " + state["error"]))
            emit("error", text="GStreamer error: " + state["error"])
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
                # where this pass starts in the stream's own timestamps (file time 0)
                emit("loop", n=state["loops"], base=cnt.pes(ts["offset"]))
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
        cnt.on_shift = lambda: emit("loop", n=0, base=cnt.pes(0))

    if EVENTS:
        # Commands from the app, one per line. The end of stdin (the app or the SSH session
        # is gone) stops the sender, so the Jetson never keeps sending on its own.
        pending = {"text": b"", "heard": time.time()}

        def on_stdin(fd, cond):
            try:
                data = os.read(fd, 4096) if cond & GLib.IO_IN else b""
            except OSError:
                data = b""
            now = time.time()
            if not data:
                loop.quit()
                return False
            pending["text"] += data
            pending["heard"] = now
            while b"\n" in pending["text"]:
                line, pending["text"] = pending["text"].split(b"\n", 1)
                line = line.decode("ascii", "replace").strip()
                if line == "q":
                    loop.quit()
                    return False
                if line.startswith("t "):
                    emit("clock", id=line[2:], t=now)
            return True

        GLib.io_add_watch(sys.stdin.fileno(), GLib.IO_IN | GLib.IO_HUP | GLib.IO_ERR, on_stdin)

        if args.watchdog > 0:
            def watchdog():
                if time.time() - pending["heard"] > args.watchdog:
                    print("No word from the app for %g s (the link or the SSH session is gone): stopping." % args.watchdog)
                    sys.stdout.flush()
                    loop.quit()
                    return False
                return True

            GLib.timeout_add_seconds(1, watchdog)

    for s in (2, 15, 1):      # SIGINT, SIGTERM, SIGHUP
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, s, lambda *a: (loop.quit(), False)[1])

    print("Sending %s" % what)
    print("  to rtp://%s:%d  (MPEG-TS in RTP)%s, interface %s" %
          (host, args.port, ", DSCP %d" % args.dscp if args.dscp >= 0 else "", iface))
    if pacer:
        print("  paced: at most %d kbit/s, spread evenly" % args.pace_kbps)
    print("Start pc_receiver.bat on the PC to see the video. Ctrl+C to stop.\n")
    emit("start", what=what, codec=codec, fps=nominal_fps, host=host, port=args.port, file=bool(is_file),
         pace_kbps=args.pace_kbps or None)

    # Resolve the PC's MAC address first: while ARP is pending Linux keeps only 3
    # packets, so the first keyframe (with SPS/PPS) would be cut and the PC would
    # wait for the next one before showing anything.
    subprocess.call(["ping", "-c", "1", "-W", "1", host], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    if pipe.set_state(Gst.State.PLAYING) == Gst.StateChangeReturn.FAILURE or (
            rd["p"] is not None and rd["p"].set_state(Gst.State.PLAYING) == Gst.StateChangeReturn.FAILURE):
        die("The pipeline did not start (%s)." % ("cannot play the file" if is_file else "camera busy or missing?"))
        for p in (rd["p"], pipe):
            if p is not None:
                p.set_state(Gst.State.NULL)
        return 1

    tx_path = "/sys/class/net/%s/statistics/" % iface
    prev = {"pkts": 0, "bytes": 0, "frames": 0, "keys": 0, "pace_drop": 0,
            "eth": read_int(tx_path + "tx_bytes"), "drop": read_int(tx_path + "tx_dropped"),
            "cpu": cpu_times()}
    totals = {"lines": 0, "fps_sum": 0.0, "fps_n": 0, "start": time.time()}
    csv = CsvLog(args.csv, "jetson_tx", ["time", "out_mbps", "pkt_s", "fps", "keyframes", "loops",
                                         "eth_tx_mbps", "tx_drop", "cpu_pct", "temp_c"])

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
        if totals["lines"] % 20 == 0 and not EVENTS:
            print(HEADER + ("  pace-ms  pace-drop" if pacer else ""))
        pace_ms = pace_drop = None
        if pacer:
            pace_ms, pace_drop = pacer.peak_ms(), pacer.dropped - prev["pace_drop"]
            prev["pace_drop"] = pacer.dropped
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
        if EVENTS:
            # the same values, and one (timestamp, clock) pair: when that frame was handed to the network
            stamp = cnt.stamp
            emit("tx", out_mbps=round((b - prev["bytes"]) * 8 / 1e6, 3), pkt_s=p - prev["pkts"], fps=fps,
                 keyframes=k - prev["keys"], loops=state["loops"],
                 eth_tx_mbps=round(eth_mbps, 3) if eth_mbps is not None else None, tx_drop=drop_d,
                 cpu_pct=round(cpu_pct, 1) if cpu_pct is not None else None, temp_c=temp,
                 dts=cnt.pes(stamp[0]) if stamp else None, wall=stamp[1] if stamp else None,
                 pace_ms=round(pace_ms) if pacer else None, pace_drop=pace_drop)
        else:
            print("%s  %s  %s  %-5d  %-5d  %-11s  %-7s  %s  %s" % (
                time.strftime("%H:%M:%S"), rate, fps_txt, k - prev["keys"], state["loops"],
                ("%.1f" % eth_mbps) if eth_mbps is not None else "n/a",
                (red("+%d" % drop_d) if drop_d else "+0") if drop_d is not None else "n/a",
                ("%3.0f%%" % cpu_pct) if cpu_pct is not None else " n/a",
                ("%4.1fC" % temp) if temp is not None else "n/a")
                + ("  %7.0f  %s" % (pace_ms, red("+%d" % pace_drop) if pace_drop else "+0") if pacer else ""), flush=True)
        csv.row(time.strftime("%H:%M:%S"), (b - prev["bytes"]) * 8 / 1e6, p - prev["pkts"], fps, k - prev["keys"],
                state["loops"], eth_mbps, drop_d, cpu_pct, temp)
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
    if pacer:
        pacer.close(flush_s=2.5)        # what still waits (--once: the end of the file)

    dur = time.time() - totals["start"]
    print("\n=== Summary (%.0f s) ===" % dur)
    print("Sent RTP:          %d packets, %.1f MB, average %.2f Mbps" %
          (cnt.pkts, cnt.bytes / 1e6, cnt.bytes * 8 / 1e6 / max(dur, 1)))
    print("Frames:            %d (%d keyframes)" % (cnt.frames, cnt.keys))
    if totals["fps_n"]:
        print("Average fps:       %.1f" % (totals["fps_sum"] / totals["fps_n"]))
    if is_file:
        print("File loops:        %d" % state["loops"])
    if pacer:
        print("Paced:             at most %d kbit/s, %d packets dropped by the pacing" % (args.pace_kbps, pacer.dropped))
    csv.summary("duration_s", round(dur))
    csv.summary("packets", cnt.pkts)
    csv.summary("mb", cnt.bytes / 1e6)
    csv.summary("avg_mbps", cnt.bytes * 8 / 1e6 / max(dur, 1))
    csv.summary("frames", cnt.frames)
    csv.summary("keyframes", cnt.keys)
    csv.summary("avg_fps", totals["fps_sum"] / totals["fps_n"] if totals["fps_n"] else None)
    if is_file:
        csv.summary("loops", state["loops"])
    if pacer:
        csv.summary("pace_kbps", args.pace_kbps)
        csv.summary("pace_drop", pacer.dropped)
    if state["error"]:
        csv.summary("error", state["error"])
    csv.close()
    emit("end", duration_s=round(dur), packets=cnt.pkts, mb=round(cnt.bytes / 1e6, 3),
         avg_mbps=round(cnt.bytes * 8 / 1e6 / max(dur, 1), 3), frames=cnt.frames, keyframes=cnt.keys,
         avg_fps=round(totals["fps_sum"] / totals["fps_n"], 2) if totals["fps_n"] else None,
         loops=state["loops"], error=state["error"], pace_drop=pacer.dropped if pacer else None)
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
