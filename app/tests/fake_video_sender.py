#!/usr/bin/env python3
"""A stand-in for the Jetson's video_tx.py --events, for the app's tests (no Jetson needed).

ffmpeg makes a test picture (H.264 in MPEG-TS in RTP) and sends it to this script, which hands
the packets on to the app's port and speaks video_tx.py's protocol: "##TG {json}" lines on stdout
("start", "loop", "tx" once a second, "clock", "end"), commands on stdin ("t <id>", "q", or its end).

It can damage the stream in a known way, so the app's counters can be checked exactly:
  --drop-at N    of every 50 packets, the N-th is not sent
  --swap-at N    of every 50 packets, the N-th is sent after the one that follows it
  --cut-at N     of every 50 packets, the N-th is sent 100 bytes short (it arrives, but not whole)
  --flip-at N    of every 50 packets, the N-th has the first byte of its second MPEG-TS packet changed
  --report FILE  how many were sent, dropped, swapped, cut and flipped, written at the end (JSON)
  --config FILE  JSON with "drop_at" / "swap_at" / "cut_at" / "flip_at", read at the start (a test sets it per session)
  --encode-only OUT  sends nothing: writes a raw H.264 / H.265 "copy as sent" of one pass (as video_tx.py does)
  --pace-kbps N  sends through the Jetson sender's own pacing (video_stream/jetson/pacer.py), as video_tx.py does

The app starts it with the arguments it would give video_tx.py (--file, --mode, --host, --port, ...).
"""
import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time

_lock = threading.Lock()
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "video_stream", "jetson"))


def emit(kind, **values):
    values["type"] = kind
    with _lock:
        sys.stdout.write("##TG " + json.dumps(values) + "\n")
        sys.stdout.flush()


def ts33(b):
    return ((b[0] >> 1) & 7) << 30 | b[1] << 22 | (b[2] >> 1) << 15 | b[3] << 7 | b[4] >> 1


def frame_starts(data):
    """(pts, dts, keyframe) of every video frame that starts in this RTP packet."""
    out = []
    off = 12 + 4 * (data[0] & 0x0F)
    while off + 188 <= len(data):
        p = data[off:off + 188]
        off += 188
        if p[0] != 0x47 or not p[1] & 0x40:
            continue
        afc = (p[3] >> 4) & 3
        start, key = 4, False
        if afc & 2:
            key = p[4] > 0 and bool(p[5] & 0x40)
            start = 5 + p[4]
        if not afc & 1 or start + 14 > 188:
            continue
        if p[start:start + 3] == b"\x00\x00\x01" and 0xE0 <= p[start + 3] <= 0xEF and p[start + 7] & 0x80:
            pts = ts33(p[start + 9:start + 14])
            dts = ts33(p[start + 14:start + 19]) if p[start + 7] & 0x40 and start + 19 <= 188 else pts
            out.append((pts, dts, key))
    return out


def find_ffmpeg():
    hit = shutil.which("ffmpeg")
    if hit:
        return hit
    base = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "WinGet", "Packages")
    for root, _dirs, files in os.walk(base):
        if "ffmpeg.exe" in files and "Gyan.FFmpeg" in root:
            return os.path.join(root, "ffmpeg.exe")
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=5004)
    ap.add_argument("--mode", default="copy")
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--drop-at", type=int, default=-1)
    ap.add_argument("--swap-at", type=int, default=-1)
    ap.add_argument("--ssrc", type=int, default=-1, help="the RTP stream id to put in every packet (as video_tx.py --ssrc)")
    ap.add_argument("--ts-per-packet", type=int, default=7)
    ap.add_argument("--cut-at", type=int, default=-1)
    ap.add_argument("--pace-kbps", type=int, default=0)
    ap.add_argument("--encode-only", default=None)
    ap.add_argument("--codec", default="h264")
    ap.add_argument("--flip-at", type=int, default=-1)
    ap.add_argument("--report", default=None)
    ap.add_argument("--config", default=None)
    ap.add_argument("--clip-seconds", type=float, default=4.0, help="a new pass over the 'file' every N seconds")
    args, _rest = ap.parse_known_args()
    if args.config and os.path.isfile(args.config):
        with open(args.config) as f:
            cfg = json.load(f)
        args.drop_at = cfg.get("drop_at", args.drop_at)
        args.swap_at = cfg.get("swap_at", args.swap_at)
        args.cut_at = cfg.get("cut_at", args.cut_at)
        args.flip_at = cfg.get("flip_at", args.flip_at)

    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        emit("error", text="ffmpeg was not found")
        return 1
    if args.encode_only:
        h265 = args.codec == "h265"
        r = subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=320x240:rate=25",
                            "-t", str(args.clip_seconds), "-c:v", "libx265" if h265 else "libx264", "-preset", "ultrafast", "-b:v", "600k",
                            "-f", "hevc" if h265 else "h264", args.encode_only], stdin=subprocess.DEVNULL, capture_output=True)
        if r.returncode != 0:
            emit("error", text="ffmpeg could not encode: %s" % r.stderr.decode(errors="replace")[-200:])
            return 1
        emit("encoded", file=args.encode_only, bytes=os.path.getsize(args.encode_only), codec=args.codec, fps=25.0, seconds=1.0)
        return 0
    rx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    rx.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 * 1024 * 1024)
    rx.bind(("127.0.0.1", 0))
    rx.settimeout(0.2)
    tx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    dest = (args.host, args.port)

    # B-frames on purpose (as in a real file): the frames then arrive in another order than they are shown.
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-re", "-f", "lavfi", "-i", "testsrc2=size=320x240:rate=25"]
    if args.once:
        cmd += ["-t", "3"]
    cmd += ["-c:v", "libx264", "-preset", "ultrafast", "-bf", "2", "-g", "25", "-b:v", "600k", "-pix_fmt", "yuv420p",
            "-f", "rtp_mpegts", "rtp://127.0.0.1:%d?pkt_size=%d" % (rx.getsockname()[1], 12 + 188 * args.ts_per_packet)]
    enc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    stop = threading.Event()

    def commands():
        for line in sys.stdin:
            line = line.strip()
            if line == "q":
                break
            if line.startswith("t "):
                emit("clock", id=line[2:], t=time.time())
        stop.set()

    threading.Thread(target=commands, daemon=True).start()
    emit("start", what="test picture 320x240, fake sender", codec="h264", fps=25.0, host=args.host, port=args.port, file=True)

    n = sent = dropped = swapped = cut = flipped = 0
    held = pending_drop = None
    frames = keys = sec_pkts = sec_bytes = sec_frames = sec_keys = loops = 0
    base = None
    stamp = None
    next_tick = time.time() + 1
    t0 = time.time()

    ssrc = args.ssrc.to_bytes(4, "big") if args.ssrc > 0 else None

    pacer = None
    if args.pace_kbps:
        from pacer import Pacer
        pacer = Pacer(args.host, args.port, args.pace_kbps)

    def forward(d):
        nonlocal sent
        if ssrc:
            d = d[:8] + ssrc + d[12:]
        if pacer:
            pacer.put(d)
        else:
            tx.sendto(d, dest)
        sent += 1

    while not stop.is_set():
        try:
            data = rx.recv(65535)
        except socket.timeout:
            data = None
            if enc.poll() is not None:
                break
        now = time.time()
        if data:
            for pts, dts, key in frame_starts(data):
                frames += 1
                sec_frames += 1
                if key:
                    keys += 1
                    sec_keys += 1
                stamp = (dts, now)
                if base is None:
                    base = pts
                    emit("loop", n=0, base=base)
                elif pts - base >= args.clip_seconds * 90000:
                    base += int(args.clip_seconds * 90000)
                    loops += 1
                    emit("loop", n=loops, base=base)
            sec_pkts += 1
            sec_bytes += len(data)
            k = n % 50
            n += 1
            if k == args.drop_at:
                pending_drop = True             # counted once a later packet shows the gap
            elif k == args.swap_at and held is None:
                held = data
            else:
                if k == args.cut_at and len(data) > 300:
                    data = data[:-100]
                    cut += 1
                elif k == args.flip_at and len(data) >= 12 + 2 * 188:
                    data = data[:200] + b"\x00" + data[201:]
                    flipped += 1
                forward(data)
                if pending_drop:
                    dropped += 1
                    pending_drop = None
                if held is not None:
                    forward(held)
                    swapped += 1
                    held = None
        if now >= next_tick:
            next_tick += 1
            emit("tx", out_mbps=round(sec_bytes * 8 / 1e6, 3), pkt_s=sec_pkts, fps=sec_frames, keyframes=sec_keys, loops=loops,
                 eth_tx_mbps=None, tx_drop=0, cpu_pct=12.5, temp_c=40.0,
                 dts=stamp[0] if stamp else None, wall=stamp[1] if stamp else None,
                 pace_ms=round(pacer.peak_ms()) if pacer else None, pace_drop=0 if pacer else None)
            sec_pkts = sec_bytes = sec_frames = sec_keys = 0

    if held is not None:
        forward(held)
    if pacer:
        pacer.close(flush_s=2.5)
    if enc.poll() is None:
        enc.kill()
    enc.wait()
    if args.report:
        with open(args.report, "w") as f:
            json.dump({"sent": sent, "dropped": dropped, "swapped": swapped, "cut": cut, "flipped": flipped, "frames": frames,
                       "pace_kbps": args.pace_kbps, "pace_drop": pacer.dropped if pacer else 0}, f)
    emit("end", duration_s=round(time.time() - t0), packets=sent, frames=frames, keyframes=keys, loops=loops, error=None)
    return 0


if __name__ == "__main__":
    sys.exit(main())
