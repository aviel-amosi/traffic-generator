#!/usr/bin/env python3
"""Jetson-side check for the RF profile (step 5 of the PC's setup_network.bat).

While the cables are on the modems there is no management link, so the Jetson reports by itself:
once a second it
  - pings its gateway (the ADT) and the PC,
  - counts the pings (echo requests) that reach its RF address, by source address, and checks
    that it has a route back to each source. The PC's pings carry a fixed pattern (PING_MARK):
    they are counted apart from the pings of other computers, whatever address the modems
    translate them to,
  - sends one JSON line over UDP to the PC (PC:port). If the PC gets it, Jetson -> PC works.
It also listens on UDP port (the same socket): the PC -> Jetson check of setup_network.ps1 sends
datagrams that start with UDP_MARK to the Jetson's address as the PC sees it (through the ADT).
Each one is counted by source address and answered (UDP_ECHO + the rest of the datagram), so the PC
sees both whether they arrived and whether the way back works.
The same summary is written to a state file (key=value lines) that `setup_network.sh --info`
shows over the direct cable in the next run.

The counters restart when the cable link comes back up (the cable was moved to the modem).
Started by `setup_network.sh --apply --probe ...` (as root: counting pings needs a raw socket).
Stops by itself after --minutes, or when the next apply stops it.

    rf_probe.py --pc 172.25.1.10 --gw 192.168.168.1 --ip 192.168.168.100 --iface eth0
                [--port 5299] [--minutes 20] [--state FILE]
Python 3.6 (JetPack 4.4), standard library only.
"""
import argparse
import collections
import json
import os
import select
import signal
import socket
import subprocess
import sys
import time

VERSION = 2
PING_MARK = b"setup_ne"    # start of the data of setup_network.ps1's pings ("setup_network!" repeated)
UDP_MARK = b"setup_network! udp"     # start of the PC's UDP check datagrams
UDP_ECHO = b"setup_network! echo"    # start of this probe's answers to them


def read_snmp_out_echo_reps():
    """Echo replies this host has sent (all interfaces), from /proc/net/snmp."""
    try:
        with open("/proc/net/snmp") as f:
            lines = [l.split() for l in f if l.startswith("Icmp:")]
        names, values = lines[0], lines[1]
        return int(values[names.index("OutEchoReps")])
    except (OSError, IndexError, ValueError):
        return None


def carrier(iface):
    try:
        with open("/sys/class/net/%s/carrier" % iface) as f:
            return f.read().strip() == "1"
    except OSError:
        return False


def has_route(ip, cache):
    if ip not in cache:
        cache[ip] = subprocess.call(["ip", "-4", "route", "get", ip],
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) == 0
    return cache[ip]


def start_ping(ip):
    return subprocess.Popen(["ping", "-c", "1", "-W", "1", "-n", ip],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def finish_ping(p):
    try:
        return p.wait(timeout=2) == 0
    except subprocess.TimeoutExpired:
        p.kill()
        return False


def parse_echo_request(data, my_ip):
    """(source, from_pc) for a ping (echo request) to my_ip in a raw IPv4 packet, else None.
    from_pc: its data starts with PING_MARK, i.e. it was sent by setup_network.ps1."""
    if len(data) < 28:
        return None
    ihl = (data[0] & 0x0F) * 4
    if len(data) < ihl + 8 or data[ihl] != 8:               # 8 = echo request
        return None
    if socket.inet_ntoa(data[16:20]) != my_ip:               # only pings to the RF address
        return None
    return socket.inet_ntoa(data[12:16]), data[ihl + 8:ihl + 8 + len(PING_MARK)] == PING_MARK


def write_state(path, state):
    if not path:
        return
    tmp = path + ".tmp"
    try:
        with open(tmp, "w") as f:
            for k, v in state.items():
                f.write("%s=%s\n" % (k, v))
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except OSError:
        pass


class Counters:
    def __init__(self):
        self.since = time.time()
        self.gw_tries = self.gw_ok = 0
        self.pc_tries = self.pc_ok = 0
        self.echo_from = collections.OrderedDict()   # source -> count, pings of other computers
        self.pc_from = collections.OrderedDict()     # source -> count, the PC's (marked) pings
        self.udp_from = collections.OrderedDict()    # source -> count, the PC's UDP check datagrams
        self.udp_echoed = 0
        self.out_base = read_snmp_out_echo_reps()
        self.gw_recent = collections.deque(maxlen=5)
        self.pc_recent = collections.deque(maxlen=5)

    def echo_out(self):
        now = read_snmp_out_echo_reps()
        if now is None or self.out_base is None:
            return -1
        return max(0, now - self.out_base)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--pc", required=True, help="the PC's address in the profile")
    ap.add_argument("--gw", required=True, help="the Jetson's gateway (ADT)")
    ap.add_argument("--ip", required=True, help="the Jetson's own address in the profile")
    ap.add_argument("--iface", default="eth0")
    ap.add_argument("--port", type=int, default=5299)
    ap.add_argument("--minutes", type=float, default=20)
    ap.add_argument("--state", default="")
    a = ap.parse_args()

    # Raw ICMP socket: the kernel gives it a copy of every ICMP packet that arrives (needs root).
    raw = None
    try:
        raw = socket.socket(socket.AF_INET, socket.SOCK_RAW, socket.IPPROTO_ICMP)
        raw.setblocking(False)
    except (OSError, PermissionError):
        raw = None
    udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    udp_listen = True
    try:
        udp.bind(("", a.port))
    except OSError:
        udp_listen = False      # the port is taken: reports are still sent, the PC's datagrams are not seen
    udp.setblocking(False)

    started = time.time()
    end = started + a.minutes * 60
    c = Counters()
    routes = {}
    sent = 0
    link_ups = 0
    was_up = carrier(a.iface)
    seq = 0
    stop = {"why": "time"}

    def on_term(signum, frame):
        stop["why"] = "stopped"
        raise SystemExit(0)
    signal.signal(signal.SIGTERM, on_term)
    signal.signal(signal.SIGINT, on_term)

    state = collections.OrderedDict()

    def build(running):
        no_route = [s for s in list(c.pc_from) + list(c.echo_from) if not has_route(s, routes)]
        state.clear()
        state["version"] = VERSION
        state["started"] = int(started)
        state["updated"] = int(time.time())
        state["running"] = 1 if running else 0
        state["ended"] = "" if running else stop["why"]
        state["seconds"] = int(time.time() - c.since)
        state["link_ups"] = link_ups
        state["jetson"] = a.ip
        state["gw"] = a.gw
        state["gw_ok"] = 1 if any(c.gw_recent) else 0
        state["gw_tries"] = c.gw_tries
        state["gw_answered"] = c.gw_ok
        state["pc"] = a.pc
        state["pc_ok"] = 1 if any(c.pc_recent) else 0
        state["pc_tries"] = c.pc_tries
        state["pc_answered"] = c.pc_ok
        state["echo_watch"] = 1 if raw else 0
        state["pc_echo_in"] = sum(c.pc_from.values())
        state["pc_echo_from"] = " ".join("%s:%d" % kv for kv in list(c.pc_from.items())[:5])
        state["echo_in"] = sum(c.echo_from.values()) + sum(c.pc_from.values())
        state["echo_out"] = c.echo_out()
        state["echo_from"] = " ".join("%s:%d" % kv for kv in list(c.echo_from.items())[:5])
        state["udp_listen"] = 1 if udp_listen else 0
        state["pc_udp_in"] = sum(c.udp_from.values())
        state["pc_udp_from"] = " ".join("%s:%d" % kv for kv in list(c.udp_from.items())[:5])
        state["pc_udp_echoed"] = c.udp_echoed
        state["no_route"] = " ".join(no_route[:5])
        state["reports_sent"] = sent
        return state

    try:
        while time.time() < end:
            t0 = time.time()
            seq += 1

            up = carrier(a.iface)
            if up and not was_up:
                # The cable was (re)connected - most likely moved to the modem: start counting again.
                link_ups += 1
                c = Counters()
                routes.clear()
            was_up = up

            pg, pp = start_ping(a.gw), start_ping(a.pc)
            watch = [x for x in (raw, udp if udp_listen else None) if x is not None]
            while watch:
                left = t0 + 1.0 - time.time()
                if left <= 0:
                    break
                ready, _, _ = select.select(watch, [], [], left)
                if not ready:
                    break
                if raw in ready:
                    try:
                        ping = parse_echo_request(raw.recv(2048), a.ip)
                    except OSError:
                        ping = None
                    if ping:
                        src, from_pc = ping
                        book = c.pc_from if from_pc else c.echo_from
                        book[src] = book.get(src, 0) + 1
                if udp in ready:
                    try:
                        data, addr = udp.recvfrom(2048)
                    except OSError:
                        continue
                    if data.startswith(UDP_MARK):
                        c.udp_from[addr[0]] = c.udp_from.get(addr[0], 0) + 1
                        try:
                            udp.sendto(UDP_ECHO + data[len(UDP_MARK):], addr)
                            c.udp_echoed += 1
                        except OSError:
                            pass
            gw_ok, pc_ok = finish_ping(pg), finish_ping(pp)
            c.gw_tries += 1
            c.gw_ok += gw_ok
            c.gw_recent.append(gw_ok)
            c.pc_tries += 1
            c.pc_ok += pc_ok
            c.pc_recent.append(pc_ok)

            build(True)
            msg = dict(state)
            msg["seq"] = seq
            try:
                udp.sendto(json.dumps(msg).encode(), (a.pc, a.port))
                sent += 1
            except OSError:
                pass
            write_state(a.state, state)

            rest = t0 + 1.0 - time.time()
            if rest > 0:
                time.sleep(rest)
    finally:
        build(False)
        write_state(a.state, state)
    return 0


if __name__ == "__main__":
    sys.exit(main())
