"""Packet pacing for the video sender: spreads the packets over time with a token bucket.

The encoder hands every frame to the network as one burst of back-to-back packets at the Ethernet
line rate. A narrow radio has a small buffer and drops much of such a burst, even when the average
rate is far below its capacity. The worst burst comes at every new pass over a file: the encoder is
started again, and its first keyframe is several times larger than the later ones.

Pacer takes the packets as they come (put) and sends them from its own thread at no more than the
given rate, allowing a burst of only a couple of packets. Packets wait in a queue meanwhile; when the
queue holds more than max_queue_ms of sending, new packets are dropped (counted) instead of making
the delay grow without end. Pure Python, no root: only this sender's packets are paced.
"""
import collections
import socket
import threading
import time

UDP_IP_HEADER = 28          # counted with every packet: what the link carries


class Pacer:
    def __init__(self, host, port, kbps, dscp=-1, max_queue_ms=2000, burst_bytes=0):
        self.dest = (host, port)
        self.rate = kbps * 1000 / 8.0                       # bytes per second on the link
        self.depth = float(max(burst_bytes, 3000))          # the bucket: about two full packets
        self.limit = self.rate * max_queue_ms / 1000.0      # most bytes waiting
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 1 << 20)
        if dscp >= 0:
            self.sock.setsockopt(socket.IPPROTO_IP, socket.IP_TOS, dscp << 2)
        self.q = collections.deque()
        self.queued = 0                                     # bytes in the queue (with headers)
        self.cv = threading.Condition()
        self.closed = False
        self.sent = self.dropped = self.send_errors = 0
        self.peak = 0                                       # most bytes waiting since peak_ms() was read
        self.t = threading.Thread(target=self._run, name="pacer", daemon=True)
        self.t.start()

    def put(self, data):
        """Queue one packet; False when it was dropped because the queue is full."""
        cost = len(data) + UDP_IP_HEADER
        with self.cv:
            if self.closed:
                return False
            if self.queued + cost > self.limit and self.q:
                self.dropped += 1
                return False
            self.q.append(data)
            self.queued += cost
            self.peak = max(self.peak, self.queued)
            self.cv.notify()
        return True

    def queue_ms(self):
        with self.cv:
            return self.queued * 1000.0 / self.rate

    def peak_ms(self):
        """The longest wait in the queue since the last call, in milliseconds of sending."""
        with self.cv:
            peak, self.peak = self.peak, self.queued
        return peak * 1000.0 / self.rate

    def close(self, flush_s=0.0):
        """Stop the thread; with flush_s, first let the queue empty for up to that long."""
        end = time.monotonic() + flush_s
        while flush_s and time.monotonic() < end:
            with self.cv:
                if not self.q:
                    break
            time.sleep(0.01)
        with self.cv:
            self.closed = True
            self.q.clear()
            self.queued = 0
            self.cv.notify()
        self.t.join(1.0)
        self.sock.close()

    def _run(self):
        tokens, last = self.depth, time.monotonic()
        catch_up = self.rate * 0.02
        while True:
            with self.cv:
                idle = not self.q
                while not self.q and not self.closed:
                    self.cv.wait(0.5)
                if self.closed:
                    return
                data = self.q[0]
            cost = len(data) + UDP_IP_HEADER
            now = time.monotonic()
            tokens += (now - last) * self.rate
            last = now
            # After a pause the bucket holds only its depth: a burst of a couple of packets. While
            # packets wait, a sleep that ran late is made up (up to 20 ms), so the rate holds even
            # where sleeps are coarse.
            tokens = min(tokens, self.depth if idle else self.depth + catch_up)
            if tokens < cost:
                time.sleep((cost - tokens) / self.rate)
                continue
            tokens -= cost
            with self.cv:
                if self.closed:
                    return
                self.q.popleft()
                self.queued -= cost
            try:
                self.sock.sendto(data, self.dest)
                self.sent += 1
            except OSError:
                self.send_errors += 1
