#!/usr/bin/env python3
"""Video receiver for the Jetson, with live stats once per second.

The PC (ffmpeg) sends MPEG-TS inside RTP over UDP to port 5004. This script:
  1. receives every RTP packet and checks its sequence number, so each lost,
     out-of-order or duplicate packet is counted the moment it happens;
  2. forwards the packets to 127.0.0.1:5001, where GStreamer puts them back in
     order (rtpjitterbuffer), decodes them on the hardware decoder and shows
     them on the Jetson screen;
  3. prints one line per second: input rate, lost / reordered packets, decoded
     fps, NIC FIFO overflows, socket drops, CPU and temperature.

Why RTP: on this link some UDP packets arrive out of order even with no load.
Plain MPEG-TS over UDP cannot fix that and the decoder shows artifacts; with
RTP sequence numbers the jitter buffer re-orders them.

Python 3.6+ standard library only. Stop with Ctrl+C: a summary is printed.
"""
import argparse
import glob
import os
import re
import select
import shutil
import signal
import socket
import struct
import subprocess
import sys
import threading
import time

FPS_RE = re.compile(r"rendered: (\d+), dropped: (\d+), current: ([\d.]+)")
USE_COLOR = sys.stdout.isatty()


def red(s):
    return "\033[31m%s\033[0m" % s if USE_COLOR else s


def yellow(s):
    return "\033[33m%s\033[0m" % s if USE_COLOR else s


def green(s):
    return "\033[32m%s\033[0m" % s if USE_COLOR else s


# ---------------------------------------------------------------- RTP sequence
class RtpSeqStats:
    """Loss / reorder / duplicate accounting from 16-bit RTP sequence numbers.

    A gap opens a 'missing' entry. If the packet arrives later it counts as
    reordered (and as late if it came after the jitter-buffer window). Entries
    still missing after `expire` seconds count as lost.
    """

    def __init__(self, expire=0.5, jitter_ms=200):
        self.expire = expire
        self.jitter = jitter_ms / 1000.0
        self.highest = None
        self.missing = {}       # seq -> time the gap was seen
        self.received = 0
        self.lost = 0
        self.reordered = 0
        self.late = 0           # reordered, but after the jitter-buffer window
        self.duplicates = 0
        self.restarts = 0
        self.max_delay = 0.0    # largest reorder delay seen (seconds)
        self.not_rtp = 0

    def feed(self, data, now):
        if len(data) < 12 or data[0] >> 6 != 2:
            self.not_rtp += 1
            return
        seq = struct.unpack_from("!H", data, 2)[0]
        self.received += 1
        if self.highest is None:
            self.highest = seq
            return
        d = (seq - self.highest) & 0xFFFF
        if d == 0:
            self.duplicates += 1
        elif d < 0x8000:
            if d > 3000:                    # sender restarted: start over
                self.restarts += 1
                self.missing.clear()
            else:
                for k in range(1, d):
                    self.missing[(self.highest + k) & 0xFFFF] = now
            self.highest = seq
        elif seq in self.missing:
            delay = now - self.missing.pop(seq)
            self.reordered += 1
            self.max_delay = max(self.max_delay, delay)
            if delay > self.jitter:
                self.late += 1
        else:
            self.duplicates += 1

    def expire_old(self, now):
        old = [s for s, t in self.missing.items() if now - t > self.expire]
        for s in old:
            del self.missing[s]
        self.lost += len(old)


# ---------------------------------------------------------------- system stats
def read_int(path):
    try:
        with open(path) as f:
            return int(f.read().strip())
    except (OSError, ValueError):
        return None


def nic_fifo_overflow(iface):
    """Hardware RX FIFO overflows (packets the NIC dropped before Linux saw them)."""
    try:
        out = subprocess.check_output(["ethtool", "-S", iface], stderr=subprocess.DEVNULL,
                                      universal_newlines=True, timeout=2)
    except (OSError, subprocess.SubprocessError):
        return None
    total, found = 0, False
    for line in out.splitlines():
        name, _, val = line.strip().partition(":")
        if "fifo_overflow" in name or name in ("rx_fifo_errors", "rx_missed_errors"):
            try:
                total += int(val)
                found = True
            except ValueError:
                pass
    return total if found else None


def udp_rcvbuf_errors():
    """System-wide UDP datagrams dropped because a socket buffer was full."""
    try:
        with open("/proc/net/snmp") as f:
            rows = [l.split() for l in f if l.startswith("Udp:")]
        return int(dict(zip(rows[0][1:], rows[1][1:]))["RcvbufErrors"])
    except (OSError, KeyError, IndexError, ValueError):
        return None


def socket_drops(port):
    """Drops counted on our own UDP socket (buffer full, the script was too slow)."""
    hexport = ":%04X" % port
    try:
        with open("/proc/net/udp") as f:
            for line in f:
                parts = line.split()
                if len(parts) > 12 and parts[1].upper().endswith(hexport):
                    return int(parts[12])
    except (OSError, ValueError):
        pass
    return None


def cpu_times():
    try:
        with open("/proc/stat") as f:
            vals = [int(v) for v in f.readline().split()[1:]]
        idle = vals[3] + (vals[4] if len(vals) > 4 else 0)
        return idle, sum(vals)
    except (OSError, ValueError, IndexError):
        return None


def cpu_temp():
    best = None
    for zone in glob.glob("/sys/class/thermal/thermal_zone*"):
        try:
            with open(os.path.join(zone, "type")) as f:
                ztype = f.read().strip().upper()
        except OSError:
            continue
        if "CPU" in ztype:
            t = read_int(os.path.join(zone, "temp"))
            if t is not None:
                best = t / 1000.0
    return best


def default_iface(ip_prefix="192.168.1."):
    try:
        out = subprocess.check_output(["ip", "-o", "-4", "addr", "show"], universal_newlines=True)
        for line in out.splitlines():
            parts = line.split()
            if len(parts) > 3 and parts[3].startswith(ip_prefix):
                return parts[1]
    except (OSError, subprocess.SubprocessError):
        pass
    return "eth0"


# ---------------------------------------------------------------- GStreamer
class Decoder:
    """Runs gst-launch on the forward port and keeps the latest fps reading."""

    def __init__(self, port, codec, sink, jitter_ms):
        parser = "h265parse" if codec == "h265" else "h264parse"
        cmd = ["gst-launch-1.0", "-v",
               "udpsrc", "address=127.0.0.1", "port=%d" % port, "buffer-size=4194304",
               "caps=application/x-rtp, media=video, clock-rate=90000, encoding-name=MP2T, payload=33",
               "!", "rtpjitterbuffer", "latency=%d" % jitter_ms,
               "!", "rtpmp2tdepay", "!", "tsdemux", "!", parser, "!", "nvv4l2decoder", "!",
               "fpsdisplaysink", "video-sink=%s" % sink, "text-overlay=false",
               "sync=false", "fps-update-interval=1000"]
        if shutil.which("stdbuf"):      # line-buffered output, so fps arrives every second
            cmd = ["stdbuf", "-oL"] + cmd
        self.fps = None
        self.rendered = 0
        self.dropped = 0
        self.error = None
        self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                     universal_newlines=True, bufsize=1,
                                     preexec_fn=os.setsid)
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        for line in self.proc.stdout:
            m = FPS_RE.search(line)
            if m:
                self.rendered, self.dropped = int(m.group(1)), int(m.group(2))
                self.fps = float(m.group(3))
            elif "ERROR" in line or "SIGSEGV" in line or "erroneous pipeline" in line:
                self.error = line.strip()

    def alive(self):
        return self.proc.poll() is None

    def stop(self):
        if self.alive():
            try:
                os.killpg(self.proc.pid, signal.SIGINT)
                self.proc.wait(timeout=3)
            except (OSError, subprocess.TimeoutExpired):
                os.killpg(self.proc.pid, signal.SIGKILL)


# ---------------------------------------------------------------- --csv
class CsvLog:
    """--csv FILE: one row per second with the values of the console line, and at the end the
    summary as '# key,value' rows. TrafficGenerator's History reads these files. Without --csv
    nothing is written."""

    def __init__(self, path, side, columns):
        self.f = None
        if not path:
            return
        d = os.path.dirname(os.path.abspath(path))
        if not os.path.isdir(d):
            os.makedirs(d)
        self.f = open(path, "w", newline="")
        self.f.write("# side,%s\n# started,%s\n" % (side, time.strftime("%Y-%m-%d %H:%M:%S")))
        self.f.write(",".join(columns) + "\n")
        self.f.flush()

    @staticmethod
    def _cell(v):
        if v is None:
            return ""
        if isinstance(v, float):
            return "%.3f" % v
        return str(v).replace(",", ";").replace("\n", " ")

    def row(self, *values):
        if self.f:
            self.f.write(",".join(self._cell(v) for v in values) + "\n")
            self.f.flush()

    def summary(self, key, value):
        if self.f:
            self.f.write("# %s,%s\n" % (key, self._cell(value)))

    def close(self):
        if self.f:
            self.f.close()
            self.f = None


# ---------------------------------------------------------------- main
HEADER = ("time      in-Mbps  pkt/s  lost(+/total)   reorder(+/total)  fps   dec-drop  "
          "NIC-fifo(+/total)  sock-drop  UDP-bufErr+  eth-rx-Mbps  CPU   temp")


def fmt_delta(delta, total, width, color=red):
    if delta is None:
        return "n/a".ljust(width)
    s = "+%d/%d" % (delta, total)
    return (color(s) if delta else s) + " " * max(0, width - len(s))


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--port", type=int, default=5004, help="UDP port the PC sends RTP to (5004)")
    ap.add_argument("--fwd-port", type=int, default=5001, help="local port for GStreamer (5001)")
    ap.add_argument("--codec", choices=["h264", "h265"], default="h264")
    ap.add_argument("--sink", default="nvoverlaysink",
                    help="nvoverlaysink (screen, default) or fakesink (no screen)")
    ap.add_argument("--jitter", type=int, default=200,
                    help="jitter buffer in ms: how long to wait for out-of-order packets (200)")
    ap.add_argument("--iface", default=None, help="network interface (auto: the 192.168.1.x one)")
    ap.add_argument("--no-video", action="store_true", help="only count, do not decode")
    ap.add_argument("--csv", default=None, help="also write the per-second values and the summary to this CSV file")
    args = ap.parse_args()

    iface = args.iface or default_iface()
    rx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    rx.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    rx.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 * 1024 * 1024)
    try:
        rx.bind(("0.0.0.0", args.port))
    except OSError as e:
        print("Cannot listen on UDP port %d: %s" % (args.port, e))
        print("Another receiver is probably running. Stop it with: pkill gst-launch-1.0; pkill -f video_rx")
        return 1
    fwd = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    fwd_addr = ("127.0.0.1", args.fwd_port)

    dec = None if args.no_video else Decoder(args.fwd_port, args.codec, args.sink, args.jitter)
    rtp = RtpSeqStats(jitter_ms=args.jitter)
    csv = CsvLog(args.csv, "jetson_rx", ["time", "in_mbps", "pkt_s", "lost", "reorder", "fps", "dec_drop",
                                         "nic_fifo", "sock_drop", "udp_buf_err", "eth_rx_mbps", "cpu_pct", "temp_c"])

    stop = {"now": False}

    def on_signal(signum, frame):
        stop["now"] = True
    for s in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(s, on_signal)

    print("Listening for RTP on UDP %d, interface %s, codec %s, jitter buffer %d ms, display %s" %
          (args.port, iface, args.codec, args.jitter, "off" if args.no_video else args.sink))
    print("Start the sender on the PC now (stream_video.bat). Ctrl+C to stop.\n")

    fifo0 = fifo_prev = nic_fifo_overflow(iface)
    buf0 = buf_prev = udp_rcvbuf_errors()
    eth_prev = read_int("/sys/class/net/%s/statistics/rx_bytes" % iface)
    cpu_prev = cpu_times()
    lost_prev = reord_prev = 0
    sec_bytes = sec_pkts = 0
    total_bytes = 0
    fps_sum, fps_n = 0.0, 0
    lines = 0
    t_start = time.time()
    next_tick = t_start + 1

    while not stop["now"]:
        timeout = max(0.0, next_tick - time.time())
        ready, _, _ = select.select([rx], [], [], timeout)
        if ready:
            data = rx.recv(65535)
            fwd.sendto(data, fwd_addr)
            rtp.feed(data, time.time())
            sec_bytes += len(data)
            sec_pkts += 1
        now = time.time()
        if now < next_tick:
            continue
        next_tick += 1
        if next_tick < now:             # fell behind (e.g. suspended): resync
            next_tick = now + 1

        # ---- one stats line per second
        rtp.expire_old(now)
        fifo = nic_fifo_overflow(iface)
        bufe = udp_rcvbuf_errors()
        eth = read_int("/sys/class/net/%s/statistics/rx_bytes" % iface)
        cpu = cpu_times()
        cpu_pct = None
        if cpu and cpu_prev and cpu[1] != cpu_prev[1]:
            cpu_pct = 100.0 * (1 - (cpu[0] - cpu_prev[0]) / float(cpu[1] - cpu_prev[1]))
        eth_mbps = (eth - eth_prev) * 8 / 1e6 if eth is not None and eth_prev is not None else None
        temp = cpu_temp()
        sdrop = socket_drops(args.port)

        if lines % 20 == 0:
            print(HEADER)
        lines += 1

        fifo_d = fifo - fifo_prev if fifo is not None and fifo_prev is not None else None
        buf_d = bufe - buf_prev if bufe is not None and buf_prev is not None else None
        if dec and dec.fps is not None and sec_pkts:
            fps_sum += dec.fps
            fps_n += 1

        if sec_pkts == 0:
            rate_col = red("NO INPUT".ljust(14))
        else:
            rate_col = "%7.2f  %5d" % (sec_bytes * 8 / 1e6, sec_pkts)
        fps_col = ("%5.1f" % dec.fps) if dec and dec.fps is not None else "  -  "
        ddrop_col = ("%-8d" % dec.dropped) if dec else "-       "
        line = "%s  %s  %s  %s  %s  %s  %s  %s  %s  %s  %s  %s" % (
            time.strftime("%H:%M:%S"),
            rate_col,
            fmt_delta(rtp.lost - lost_prev, rtp.lost, 14),
            fmt_delta(rtp.reordered - reord_prev, rtp.reordered, 16, yellow),
            fps_col,
            ddrop_col,
            fmt_delta(fifo_d, fifo - fifo0 if fifo is not None and fifo0 is not None else 0, 17),
            ("%-9s" % sdrop) if sdrop is not None else "n/a      ",
            ("%-11s" % (("+%d" % buf_d) if buf_d is not None else "n/a")),
            ("%-11.1f" % eth_mbps) if eth_mbps is not None else "n/a        ",
            ("%3.0f%%" % cpu_pct) if cpu_pct is not None else " n/a",
            ("%4.1fC" % temp) if temp is not None else "n/a",
        )
        print(line, flush=True)
        csv.row(time.strftime("%H:%M:%S"), sec_bytes * 8 / 1e6, sec_pkts, rtp.lost - lost_prev,
                rtp.reordered - reord_prev, dec.fps if dec else None, dec.dropped if dec else None,
                fifo_d, sdrop, buf_d, eth_mbps, cpu_pct, temp)
        if dec and dec.error:
            print(red("GStreamer: " + dec.error))
            dec.error = None
        if dec and not dec.alive():
            print(red("GStreamer stopped (exit %s). Counting continues without display." %
                      dec.proc.returncode))
            dec = None

        total_bytes += sec_bytes
        sec_bytes = sec_pkts = 0
        lost_prev, reord_prev = rtp.lost, rtp.reordered
        fifo_prev, buf_prev, eth_prev, cpu_prev = fifo, bufe, eth, cpu

    # ---- summary
    if dec:
        dec.stop()
    rtp.expire_old(time.time() + rtp.expire + 1)
    dur = time.time() - t_start
    fifo_end = nic_fifo_overflow(iface)
    buf_end = udp_rcvbuf_errors()
    print("\n=== Summary (%.0f s) ===" % dur)
    print("Received RTP:      %d packets, %.1f MB" % (rtp.received, total_bytes / 1e6))
    expected = rtp.received + rtp.lost
    if expected:
        pct = 100.0 * rtp.lost / expected
        msg = "Lost:              %d (%.3f%%)" % (rtp.lost, pct)
        print(red(msg) if rtp.lost else green(msg))
        print("Out of order:      %d (max delay %.0f ms; %d arrived after the %d ms jitter buffer)" %
              (rtp.reordered, rtp.max_delay * 1000, rtp.late, args.jitter))
    if rtp.duplicates:
        print("Duplicates:        %d" % rtp.duplicates)
    if rtp.restarts:
        print("Sender restarts:   %d" % rtp.restarts)
    if fps_n:
        print("Average fps:       %.1f" % (fps_sum / fps_n))
    if fifo_end is not None and fifo0 is not None:
        print("NIC FIFO overflow: %d" % (fifo_end - fifo0))
    if buf_end is not None and buf0 is not None:
        print("UDP buffer errors: %d (all sockets, including iperf3)" % (buf_end - buf0))
    if rtp.not_rtp:
        print(yellow("Not RTP:           %d packets (is the sender using -f rtp_mpegts?)" % rtp.not_rtp))
    csv.summary("duration_s", round(dur))
    csv.summary("packets", rtp.received)
    csv.summary("mb", total_bytes / 1e6)
    csv.summary("avg_mbps", total_bytes * 8 / 1e6 / max(dur, 1))
    csv.summary("lost", rtp.lost)
    csv.summary("lost_pct", 100.0 * rtp.lost / expected if expected else 0.0)
    csv.summary("reordered", rtp.reordered)
    csv.summary("max_delay_ms", rtp.max_delay * 1000)
    csv.summary("late", rtp.late)
    csv.summary("duplicates", rtp.duplicates)
    csv.summary("restarts", rtp.restarts)
    csv.summary("avg_fps", fps_sum / fps_n if fps_n else None)
    csv.summary("nic_fifo", fifo_end - fifo0 if fifo_end is not None and fifo0 is not None else None)
    csv.summary("udp_buf_errors", buf_end - buf0 if buf_end is not None and buf0 is not None else None)
    csv.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
