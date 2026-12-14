#!/usr/bin/env python3
"""Link integrity check: sends numbered UDP packets with known contents, so the receiver can tell
which arrived whole, which were cut short, which had bytes changed, and which never came.

The app's Video page ("Check the link") runs it over SSH and compares every packet byte by byte.
A video stream cannot show changed bytes: its packets still arrive and are counted as received,
but the picture breaks. This shows it directly, per packet size, which also finds an MTU limit.

    python3 udp_check.py --host 172.25.1.10 --port 5004
    python3 udp_check.py --host 192.168.1.180 --sizes 200,1328,1472 --count 300 --rate 200

Each packet (all numbers big-endian):
    0..3    b"TGLC"
    4..7    sequence number, counting all packets of the run from 0
    8..9    the packet's length in bytes
    10..11  number of the packet within its size
    12..15  0
    16..    byte i = (sequence * 7 + i) & 0xFF

At the end one line: RESULT {json} with what was sent (and changed on purpose, see --test-*).
Python 3.6, standard library only.
"""
import argparse
import json
import socket
import struct
import sys
import time

MAGIC = b"TGLC"


def payload(seq, size):
    head = MAGIC + struct.pack(">IHHI", seq, size, 0, 0)
    body = bytes(((seq * 7 + i) & 0xFF) for i in range(16, size))
    return bytearray(head + body)


def main():
    ap = argparse.ArgumentParser(description="Sends UDP packets with known contents, to check a link (see the top of the file).")
    ap.add_argument("--host", required=True, help="the receiver's address")
    ap.add_argument("--port", type=int, default=5004)
    ap.add_argument("--sizes", default="200,600,1000,1200,1328,1400,1472,2000",
                    help="UDP payload sizes in bytes, 16..8000 (1472 is the largest that fits a 1500-byte link unsplit)")
    ap.add_argument("--count", type=int, default=150, help="packets per size")
    ap.add_argument("--rate", type=float, default=100, help="packets per second")
    ap.add_argument("--dscp", type=int, default=-1)
    # For testing the receiver: change packets on purpose, every Nth (counted per size, from 1).
    ap.add_argument("--test-change", type=int, default=0, help=argparse.SUPPRESS)
    ap.add_argument("--test-cut", type=int, default=0, help=argparse.SUPPRESS)
    ap.add_argument("--test-drop", type=int, default=0, help=argparse.SUPPRESS)
    a = ap.parse_args()

    try:
        sizes = [int(x) for x in a.sizes.split(",") if x.strip()]
    except ValueError:
        print("Bad --sizes: %s" % a.sizes)
        return 2
    if not sizes or any(x < 16 or x > 8000 for x in sizes) or not 1 <= a.count <= 100000 or not 1 <= a.rate <= 20000:
        print("Bad values: sizes 16..8000, count 1..100000, rate 1..20000")
        return 2

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 1 << 20)
    if a.dscp >= 0:
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_TOS, (a.dscp & 63) << 2)
    dest = (a.host, a.port)

    result = {"host": a.host, "port": a.port, "count": a.count, "rate": a.rate, "sizes": []}
    seq = 0
    gap = 1.0 / a.rate
    t_next = time.time()
    print("Sending %d packets of each size %s to %s:%d, %g per second" % (a.count, sizes, a.host, a.port, a.rate))
    sys.stdout.flush()
    for size in sizes:
        r = {"size": size, "first": seq, "sent": 0, "errors": 0, "changed": 0, "cut": 0, "dropped": 0}
        for n in range(1, a.count + 1):
            pkt = payload(seq, size)
            struct.pack_into(">H", pkt, 10, n - 1)
            if a.test_drop and n % a.test_drop == 0:
                r["dropped"] += 1             # counted as sent: it stands for a packet the link lost
                r["sent"] += 1
                pkt = None
            elif a.test_cut and n % a.test_cut == 0:
                pkt = pkt[:max(16, size // 2)]
                r["cut"] += 1
            elif a.test_change and n % a.test_change == 0 and size > 20:
                pkt[size - 3] ^= 0xFF
                r["changed"] += 1
            if pkt is not None:
                try:
                    sock.sendto(bytes(pkt), dest)
                    r["sent"] += 1
                except OSError:
                    r["errors"] += 1          # e.g. "message too long" for a size above the link's MTU with DF
            seq += 1
            t_next += gap
            wait = t_next - time.time()
            if wait > 0:
                time.sleep(wait)
            elif wait < -1:
                t_next = time.time()
        r["last"] = seq - 1
        result["sizes"].append(r)
    time.sleep(0.3)
    print("RESULT " + json.dumps(result))
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
