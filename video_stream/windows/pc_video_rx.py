#!/usr/bin/env python3
"""Video receiver for the PC, with live stats once per second.

The Jetson (video_tx.py, started by jetson_sender.bat) sends MPEG-TS inside RTP
over UDP to port 5004. This script:
  1. receives every RTP packet and checks its sequence number, so each lost,
     out-of-order or duplicate packet is counted the moment it happens;
  2. counts the video frames and keyframes inside the MPEG-TS;
  3. forwards the packets to 127.0.0.1:15004, where ffplay shows the video;
  4. prints one line per second, and a summary on Ctrl+C.

The counting is the same code the Jetson receiver (video_rx.py) uses.
Run it with pc_receiver.bat (it finds ffplay and checks the firewall).
"""
import argparse
import os
import select
import socket
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
for d in (os.path.join(HERE, "..", "jetson"), HERE):
    if os.path.isfile(os.path.join(d, "video_rx.py")):
        sys.path.insert(0, d)
        break
from video_rx import CsvLog, RtpSeqStats, fmt_delta, green, red, yellow  # noqa: E402

os.system("")       # turn on ANSI colours in the Windows console


# ---------------------------------------------------------------- MPEG-TS
def rtp_payload_offset(data):
    """Length of the RTP header (fixed part + CSRCs + extension)."""
    off = 12 + 4 * (data[0] & 0x0F)
    if data[0] & 0x10 and len(data) >= off + 4:
        off += 4 + 4 * int.from_bytes(data[off + 2:off + 4], "big")
    return off


class TsFrames:
    """Counts video frames (one PES per frame) and keyframes (random access flag)."""

    def __init__(self):
        self.frames = 0
        self.keys = 0

    def feed(self, data):
        if len(data) < 12 or data[0] >> 6 != 2:
            return
        off = rtp_payload_offset(data)
        while off + 188 <= len(data):
            p = data[off:off + 188]
            off += 188
            if p[0] != 0x47 or not p[1] & 0x40:          # sync byte, payload_unit_start
                continue
            afc = (p[3] >> 4) & 3
            start = 4
            rai = False
            if afc & 2:                                  # adaptation field
                af_len = p[4]
                rai = af_len > 0 and bool(p[5] & 0x40)
                start = 5 + af_len
            if not afc & 1 or start + 4 > 188:
                continue
            if p[start] == 0 and p[start + 1] == 0 and p[start + 2] == 1 and 0xE0 <= p[start + 3] <= 0xEF:
                self.frames += 1
                if rai:
                    self.keys += 1


# ---------------------------------------------------------------- ffplay
class Player:
    def __init__(self, ffplay, port, title):
        cmd = [ffplay, "-hide_banner", "-nostats", "-loglevel", "error", "-fflags", "nobuffer", "-flags", "low_delay",
               "-framedrop", "-window_title", title, "rtp://127.0.0.1:%d" % port]
        flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)     # our Ctrl+C is not ffplay's
        self.error = None
        self.proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.PIPE, universal_newlines=True, creationflags=flags)
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        for line in self.proc.stderr:
            line = line.strip()
            if line and not any(s in line for s in ("non-existing PPS", "no frame!", "Last message repeated")):
                self.error = line

    def alive(self):
        return self.proc.poll() is None

    def stop(self):
        if self.alive():
            self.proc.terminate()


# ---------------------------------------------------------------- main
HEADER = "time      in-Mbps  pkt/s  lost(+/total)   reorder(+/total)  fps   keyfr  video"


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--port", type=int, default=5004, help="UDP port the Jetson sends RTP to (5004)")
    ap.add_argument("--fwd-port", type=int, default=15004, help="local port for ffplay (15004)")
    ap.add_argument("--ffplay", default="ffplay", help="path to ffplay.exe")
    ap.add_argument("--no-video", action="store_true", help="only count, do not show the video")
    ap.add_argument("--jitter", type=int, default=200,
                    help="a reordered packet later than this (ms) is reported as late (200)")
    ap.add_argument("--seconds", type=float, default=0, help="stop by itself after N seconds (0 = Ctrl+C)")
    ap.add_argument("--csv", default=None, help="also write the per-second values and the summary to this CSV file")
    args = ap.parse_args()

    rx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    rx.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 8 * 1024 * 1024)
    try:
        rx.bind(("0.0.0.0", args.port))
    except OSError as e:
        print(red("Cannot listen on UDP port %d: %s" % (args.port, e)))
        print("Another receiver is probably running (close its window), or ffmpeg/ffplay is using the port.")
        return 1
    fwd = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    fwd_addr = ("127.0.0.1", args.fwd_port)

    player = None
    if not args.no_video:
        try:
            player = Player(args.ffplay, args.fwd_port, "Video from the Jetson (UDP %d)" % args.port)
        except OSError as e:
            print(red("Cannot start ffplay (%s): %s. Counting continues without video." % (args.ffplay, e)))
    rtp = RtpSeqStats(jitter_ms=args.jitter)
    ts = TsFrames()
    csv = CsvLog(args.csv, "pc_rx", ["time", "in_mbps", "pkt_s", "lost", "reorder", "fps", "keyframes", "video"])

    print("Listening for RTP on UDP %d, video window %s" % (args.port, "off" if player is None else "on"))
    print("Start the sender now (jetson_sender.bat). Ctrl+C to stop.\n")

    lost_prev = reord_prev = frames_prev = keys_prev = 0
    sec_bytes = sec_pkts = 0
    total_bytes = 0
    fps_sum, fps_n = 0.0, 0
    lines = 0
    player_note = False
    t_start = time.time()
    t_first = None
    next_tick = t_start + 1
    try:
        while True:
            timeout = max(0.0, next_tick - time.time())
            ready, _, _ = select.select([rx], [], [], timeout)
            if ready:
                try:
                    data = rx.recv(65535)
                except ConnectionResetError:        # Windows: an earlier ICMP 'port unreachable'
                    continue
                now = time.time()
                if t_first is None:
                    t_first = now
                if player is not None:
                    fwd.sendto(data, fwd_addr)
                rtp.feed(data, now)
                ts.feed(data)
                sec_bytes += len(data)
                sec_pkts += 1
            now = time.time()
            if args.seconds and now - t_start >= args.seconds:
                break
            if now < next_tick:
                continue
            next_tick += 1
            if next_tick < now:
                next_tick = now + 1

            rtp.expire_old(now)
            if lines % 20 == 0:
                print(HEADER)
            lines += 1
            fps = ts.frames - frames_prev
            if sec_pkts == 0:
                rate_col = red("NO INPUT".ljust(14))
            else:
                rate_col = "%7.2f  %5d" % (sec_bytes * 8 / 1e6, sec_pkts)
                fps_sum += fps
                fps_n += 1
            if player is None:
                video = "off"
            elif player.alive():
                video = "on"
            else:
                video = yellow("closed")
            print("%s  %s  %s  %s  %-4d  %-5d  %s" % (
                time.strftime("%H:%M:%S"), rate_col,
                fmt_delta(rtp.lost - lost_prev, rtp.lost, 14),
                fmt_delta(rtp.reordered - reord_prev, rtp.reordered, 16, yellow),
                fps, ts.keys - keys_prev, video), flush=True)
            csv.row(time.strftime("%H:%M:%S"), sec_bytes * 8 / 1e6, sec_pkts, rtp.lost - lost_prev,
                    rtp.reordered - reord_prev, fps, ts.keys - keys_prev,
                    "off" if player is None else ("on" if player.alive() else "closed"))
            if player is not None and player.error:
                print(yellow("ffplay: " + player.error))
                player.error = None
            if player is not None and not player.alive() and not player_note:
                print(yellow("The video window was closed. Counting continues; Ctrl+C to stop."))
                player_note = True

            total_bytes += sec_bytes
            sec_bytes = sec_pkts = 0
            lost_prev, reord_prev = rtp.lost, rtp.reordered
            frames_prev, keys_prev = ts.frames, ts.keys
    except KeyboardInterrupt:
        pass

    if player is not None:
        player.stop()
    rtp.expire_old(time.time() + rtp.expire + 1)
    total_bytes += sec_bytes
    dur = time.time() - t_start
    print("\n=== Summary (%.0f s) ===" % dur)
    expected = rtp.received + rtp.lost
    csv.summary("duration_s", round(dur))
    csv.summary("packets", rtp.received)
    csv.summary("mb", total_bytes / 1e6)
    csv.summary("avg_mbps", total_bytes * 8 / 1e6 / max(time.time() - t_first, 1) if t_first else 0.0)
    csv.summary("lost", rtp.lost)
    csv.summary("lost_pct", 100.0 * rtp.lost / expected if expected else 0.0)
    csv.summary("reordered", rtp.reordered)
    csv.summary("max_delay_ms", rtp.max_delay * 1000)
    csv.summary("late", rtp.late)
    csv.summary("duplicates", rtp.duplicates)
    csv.summary("restarts", rtp.restarts)
    csv.summary("frames", ts.frames)
    csv.summary("keyframes", ts.keys)
    csv.summary("avg_fps", fps_sum / fps_n if fps_n else None)
    csv.close()
    if not rtp.received:
        print(red("Nothing arrived on UDP %d." % args.port))
        print("Is jetson_sender.bat running? Is the firewall rule there (pc_receiver.bat checks it)?")
        return 1
    print("Received RTP:      %d packets, %.1f MB, average %.2f Mbps" %
          (rtp.received, total_bytes / 1e6, total_bytes * 8 / 1e6 / max(time.time() - t_first, 1)))
    expected = rtp.received + rtp.lost
    pct = 100.0 * rtp.lost / expected
    msg = "Lost:              %d (%.3f%%)" % (rtp.lost, pct)
    print(red(msg) if rtp.lost else green(msg))
    print("Out of order:      %d (max delay %.0f ms; %d later than %d ms)" %
          (rtp.reordered, rtp.max_delay * 1000, rtp.late, args.jitter))
    if rtp.duplicates:
        print("Duplicates:        %d" % rtp.duplicates)
    if rtp.restarts:
        print("Sender restarts:   %d" % rtp.restarts)
    print("Frames:            %d (%d keyframes)" % (ts.frames, ts.keys))
    if fps_n:
        print("Average fps:       %.1f" % (fps_sum / fps_n))
    if rtp.not_rtp:
        print(yellow("Not RTP:           %d packets (is the sender sending RTP?)" % rtp.not_rtp))
    return 0


if __name__ == "__main__":
    sys.exit(main())
