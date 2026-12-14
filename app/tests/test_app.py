#!/usr/bin/env python3
"""Tests for the Traffic Generator app (development only: the app itself needs no Python).

Starts the app without a window on a free port - through app\\TrafficGenerator.ps1 as TrafficGenerator.bat
does, or a built EXE named in TG_EXE - and checks its API:
  - status and info, the interface's files
  - the security checks (Host header, X-TG on POST)
  - profile editing: invalid values are rejected and the file is untouched; saving the current values
    leaves network_profiles.json byte-for-byte the same (same layout as setup_network.ps1 writes)
  - the event stream
  - with the Jetson reachable on the management address: a dry run (Preview) and its events
  - History: an iperf test run by a local iperf_web is recorded, listed, shown and exported (.txt and
    .xlsx with its 7 sheets); a video session CSV is listed and exported too

    python app\\tests\\test_app.py
    set TG_EXE=<path>\\TrafficGenerator.exe  (optional: test a built EXE instead)
"""
import http.client
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
EXE = os.environ.get("TG_EXE")
LAUNCHER = os.path.join(REPO, "app", "TrafficGenerator.ps1")
PROFILES = os.path.join(REPO, "iperf_web", "windows", "network_profiles.json")
IPERF3 = os.path.join(REPO, "iperf_web", "windows", "iperf3.exe")
IPERF_WEB = os.path.join(REPO, "iperf_web", "jetson", "iperf_web.py")
PC_VIDEO_LOGS = os.path.join(REPO, "video_stream", "windows", "logs")
VIDEO_FILES = os.path.join(REPO, "video_stream", "video_file_running")
FAKE_SENDER = os.path.join(HERE, "fake_video_sender.py")
UDP_CHECK = os.path.join(REPO, "video_stream", "jetson", "udp_check.py")
TEST_CLIP = "tg_test_clip.mp4"
NO_WINDOW = 0x08000000


def read_bytes(path):
    with open(path, "rb") as f:
        return f.read()


def find_ffmpeg():
    hit = shutil.which("ffmpeg")
    if hit:
        return hit
    base = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "WinGet", "Packages")
    for root, _dirs, files in os.walk(base):
        if "ffmpeg.exe" in files and "Gyan.FFmpeg" in root:
            return os.path.join(root, "ffmpeg.exe")
    return None


FFMPEG = find_ffmpeg()


def free_udp_port():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("0.0.0.0", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class App(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.port = free_port()
        # History goes to a temporary folder; exports too, without the Save As window.
        cls.data = tempfile.mkdtemp(prefix="tg_data_")
        cls.out = tempfile.mkdtemp(prefix="tg_export_")
        cls.web = cls.iperf_srv = None
        args = ["--no-window", "--port", str(cls.port), "--root", REPO, "--data", cls.data, "--export-to", cls.out]
        # The video page's sender: a local stand-in for the Jetson (tests/fake_video_sender.py), and a short clip to "send".
        cls.sender_cfg = os.path.join(cls.data, "sender.json")
        cls.sender_report = os.path.join(cls.data, "sender_report.json")
        wrapper = os.path.join(cls.data, "fake_sender.cmd")
        with open(wrapper, "w") as f:
            f.write('@"%s" "%s" --config "%s" --report "%s" %%*\r\n' % (sys.executable, FAKE_SENDER, cls.sender_cfg, cls.sender_report))
        args += ["--video-sender", wrapper]
        # The link check's sender: the Jetson's udp_check.py run here, changing, cutting and dropping packets on purpose.
        args += ["--link-check-cmd", '"%s" "%s" --test-change 10 --test-cut 25 --test-drop 40' % (sys.executable, UDP_CHECK)]
        cls.made_video_dir = not os.path.isdir(VIDEO_FILES)
        cls.clip = None
        if FFMPEG:
            os.makedirs(VIDEO_FILES, exist_ok=True)
            cls.clip = os.path.join(VIDEO_FILES, TEST_CLIP)
            subprocess.run([FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=320x240:rate=25", "-t", "2",
                            "-c:v", "libx264", "-pix_fmt", "yuv420p", cls.clip], check=True, creationflags=NO_WINDOW)
        # A local iperf_web (HOME in a temporary folder) and iperf3 server: the app records the tests the page runs.
        if os.path.isfile(IPERF3):
            cls.home = tempfile.mkdtemp(prefix="tg_home_")
            cls.iperf_port, cls.web_port = free_port(), free_port()
            env = dict(os.environ, HOME=cls.home, USERPROFILE=cls.home)
            cls.iperf_srv = subprocess.Popen([IPERF3, "-s", "-B", "127.0.0.1", "-p", str(cls.iperf_port)],
                                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
            cls.web = subprocess.Popen([sys.executable, IPERF_WEB, "--bind", "127.0.0.1", "--port", str(cls.web_port), "--iperf", IPERF3],
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env, creationflags=NO_WINDOW)
            args += ["--record-url", "http://127.0.0.1:%d" % cls.web_port]
        if EXE:
            cmd = [EXE] + args
        else:
            cmd = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", LAUNCHER] + args
        t0 = time.time()
        cls.proc = subprocess.Popen(cmd)
        for _ in range(300):  # the script compiles the sources first
            try:
                cls.get("/api/info")
                break
            except OSError:
                time.sleep(0.1)
        print("app answered after %.1f s" % (time.time() - t0), file=sys.stderr)

    @classmethod
    def tearDownClass(cls):
        try:
            cls.post("/api/quit")
            cls.proc.wait(5)
        except Exception:
            cls.proc.kill()
        for p in (cls.web, cls.iperf_srv):
            if p and p.poll() is None:
                p.kill()
                p.wait()
        for d in (cls.data, cls.out, getattr(cls, "home", "")):
            shutil.rmtree(d, ignore_errors=True)
        if cls.clip and os.path.isfile(cls.clip):
            os.remove(cls.clip)
        if cls.made_video_dir and os.path.isdir(VIDEO_FILES) and not os.listdir(VIDEO_FILES):
            os.rmdir(VIDEO_FILES)

    @classmethod
    def request(cls, method, path, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", cls.port, timeout=60)
        h = {"Content-Type": "application/json"}
        h.update(headers or {})
        c.request(method, path, json.dumps(body) if body is not None else None, h)
        r = c.getresponse()
        data = r.read()
        c.close()
        return r.status, r.getheader("Content-Type", ""), data

    @classmethod
    def get(cls, path):
        st, ct, data = cls.request("GET", path)
        return st, (json.loads(data) if "json" in ct else data)

    @classmethod
    def post(cls, path, body=None):
        st, ct, data = cls.request("POST", path, body or {}, {"X-TG": "1"})
        return st, json.loads(data)

    # -------------------------------------------------------------- basics
    def test_info_and_status(self):
        st, info = self.get("/api/info")
        self.assertEqual(st, 200)
        with open(os.path.join(REPO, "VERSION")) as f:
            self.assertEqual(info["version"], f.read().strip())
        self.assertIn("lan", info["config"]["profiles"])
        deadline = time.time() + 12  # the monitor's first round (the radio check may wait 3 s)
        while True:
            st, s = self.get("/api/status")
            self.assertEqual(st, 200)
            if "profile" in s or time.time() > deadline:
                break
            time.sleep(0.5)
        self.assertIn(s["profile"], info["config"]["profiles"])
        for k in ("mgmt", "lan", "web", "pageHost", "gdtMs", "jetsonMs", "jetsonBy"):
            self.assertIn(k, s["links"])
        self.assertIn(s["links"]["jetsonBy"], ("tcp", "ping", "ping-mgmt"))
        self.assertIsInstance(s["links"]["jetsonMs"], int)

    def test_interface_files(self):
        for path, kind in (("/", b"<!doctype html>"), ("/app.js", b"use strict"), ("/app.css", b"--gold"),
                           ("/i18n.js", b"use strict")):
            st, data = self.get(path)
            self.assertEqual(st, 200, path)
            self.assertIn(kind, data[:400] if path != "/app.css" else data, path)
        st, html = self.get("/")
        self.assertIn(b'src="i18n.js"', html)
        st, css = self.get("/app.css")
        self.assertIn(b':root[data-theme="light"]', css)
        st, data = self.get("/icon.png")
        self.assertEqual(st, 200)
        self.assertTrue(data.startswith(b"\x89PNG"))
        st, _ = self.get("/../VERSION")
        self.assertEqual(st, 404)

    def test_security(self):
        st, _, _ = self.request("POST", "/api/quit", {})
        self.assertEqual(st, 403, "POST without X-TG must be refused")
        st, _, _ = self.request("GET", "/api/info", None, {"Host": "evil.example:%d" % self.port})
        self.assertEqual(st, 403, "a foreign Host must be refused")

    # -------------------------------------------------------------- profiles
    def test_profile_rejects_invalid_and_keeps_file(self):
        before = read_bytes(PROFILES)
        cases = [
            ("lan", {"pcIp": "192.168.1.300", "pcMask": "24", "jetsonIp": "192.168.1.100", "jetsonMask": "24"}, "pcIp"),
            ("lan", {"pcIp": "192.168.1.180", "pcMask": "24", "jetsonIp": "192.168.2.100", "jetsonMask": "24"}, "_"),
            ("lan", {"pcIp": "10.99.0.5", "pcMask": "24", "jetsonIp": "10.99.0.6", "jetsonMask": "24"}, "_"),
            ("rf", {"pcIp": "172.25.1.10", "pcMask": "24", "pcGw": "10.0.0.1", "jetsonIp": "192.168.168.100",
                    "jetsonMask": "24", "jetsonGw": "192.168.168.1", "radio": "20.20.1.105"}, "pcGw"),
            ("rf", {"pcIp": "172.25.1.10", "pcMask": "255.255.0.255", "pcGw": "172.25.1.254", "jetsonIp": "192.168.168.100",
                    "jetsonMask": "24", "jetsonGw": "192.168.168.1"}, "pcMask"),
        ]
        for name, values, field in cases:
            st, r = self.post("/api/profiles/save", {"name": name, "values": values})
            self.assertFalse(r["ok"], values)
            self.assertIn(field, r["errors"], values)
        self.assertEqual(read_bytes(PROFILES), before, "a rejected edit must not touch the file")

    def test_profile_save_same_values_keeps_layout(self):
        before = read_bytes(PROFILES)
        cfg = json.loads(before)
        try:
            for name, p in cfg["profiles"].items():
                v = {"pcIp": p["pc"]["ip"], "pcMask": str(p["pc"]["prefix"]),
                     "jetsonIp": p["jetson"]["ip"], "jetsonMask": str(p["jetson"]["prefix"])}
                if p["pc"]["routes"]:
                    v.update(pcGw=p["pc"]["routes"][0]["via"], jetsonGw=p["jetson"]["routes"][0]["via"],
                             radio=p.get("adt_radio_ip", ""))
                if not p.get("confirmed", True) or "note" in p:
                    continue  # saving marks it confirmed: the file would change on purpose
                st, r = self.post("/api/profiles/save", {"name": name, "values": v})
                self.assertTrue(r["ok"], r)
            self.assertEqual(read_bytes(PROFILES), before, "same values must give the same file")
        finally:
            with open(PROFILES, "wb") as f:
                f.write(before)

    # -------------------------------------------------------------- events
    def test_event_stream(self):
        s = socket.create_connection(("127.0.0.1", self.port), timeout=10)
        s.sendall(("GET /api/events HTTP/1.1\r\nHost: 127.0.0.1:%d\r\n\r\n" % self.port).encode())
        buf = b""
        while b"\n\n" not in buf.split(b"\r\n\r\n", 1)[-1] or b"data:" not in buf:
            buf += s.recv(65536)
        s.close()
        head, body = buf.split(b"\r\n\r\n", 1)
        self.assertIn(b"text/event-stream", head)
        ev = json.loads(body.split(b"data: ", 1)[1].split(b"\n\n", 1)[0])
        self.assertEqual(ev["type"], "hello")

    def test_traffic_events_and_history(self):
        """The adapter traffic arrives about once a second, and /api/info carries the last 60 s."""
        s = socket.create_connection(("127.0.0.1", self.port), timeout=10)
        s.sendall(("GET /api/events HTTP/1.1\r\nHost: 127.0.0.1:%d\r\n\r\n" % self.port).encode())
        buf, t0 = b"", time.time()
        while buf.count(b'"type":"traffic"') < 3 and time.time() - t0 < 8:
            buf += s.recv(65536)
        s.close()
        evs = [json.loads(chunk.split(b"\n", 1)[0]) for chunk in buf.split(b"data: ")[1:]]
        traffic = [e for e in evs if e.get("type") == "traffic"]
        self.assertGreaterEqual(len(traffic), 3, "traffic events must arrive about once a second")
        self.assertLess(time.time() - t0, 6)
        for e in traffic:
            for k in ("rx", "tx", "adapter", "speed"):
                self.assertIn(k, e)
            self.assertGreaterEqual(e["rx"], 0)
            self.assertGreaterEqual(e["tx"], 0)
        st, info = self.get("/api/info")
        h = info["traffic"]["history"]
        self.assertTrue(0 < len(h) <= 60)
        self.assertTrue(all(len(x) == 2 for x in h))

    def test_every_text_has_hebrew(self):
        """Every literal t("...") in app.js has a Hebrew entry in i18n.js."""
        import re
        js = read_bytes(os.path.join(REPO, "app", "web", "app.js")).decode("utf-8")
        he = read_bytes(os.path.join(REPO, "app", "web", "i18n.js")).decode("utf-8")
        keys = set(re.findall(r'\bt\(\s*"((?:[^"\\]|\\.)*)"', js))
        for arr in ("TITLES", "STEPS", "SEQ", "XLSX_WORDS"):  # the tables passed to t() through a variable
            m = re.search(r"const %s = ([\s\S]*?);\n" % arr, js)
            keys |= set(re.findall(r'"((?:[^"\\]|\\.)*)"', m.group(1)))
        keys -= {"dashboard", "network", "test", "jetson", "history", "video", "find", "update", "web", "ip", "browser", "iperf"}
        missing = sorted(k for k in keys if '"%s":' % k not in he)
        self.assertEqual(missing, [], "texts without Hebrew")

    def test_job_refuses_bad_profile(self):
        st, r = self.post("/api/setup", {"profile": "x; calc"})
        self.assertEqual(st, 400)

    def test_open_refuses_other_addresses(self):
        for url in ("file:///C:/Windows/win.ini", "http://example.com:80", "calc.exe", "http://1.2.3.4:80/x?y"):
            st, r = self.post("/api/open", {"url": url})
            self.assertEqual(st, 400, url)
        st, r = self.post("/api/open_path", {"path": r"C:\Windows\win.ini"})
        self.assertEqual(st, 404)

    # -------------------------------------------------------------- history and export
    def web_post(self, path, body):
        rq = urllib.request.Request("http://127.0.0.1:%d%s" % (self.web_port, path), data=json.dumps(body).encode(),
                                    headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(rq, timeout=10) as r:
            return json.loads(r.read().decode())

    def test_history_records_and_exports(self):
        if not self.web:
            self.skipTest("iperf3.exe is missing")
        # A video session file of pc_receiver.bat (removed afterwards).
        os.makedirs(PC_VIDEO_LOGS, exist_ok=True)
        csv = os.path.join(PC_VIDEO_LOGS, "pc_rx_2000-01-01_000000.csv")
        with open(csv, "w", newline="") as f:
            f.write("# side,pc_rx\n# started,2000-01-01 00:00:00\ntime,in_mbps,pkt_s,lost,reorder,fps,keyframes,video\n"
                    "00:00:01,4.250,400,0,0,30,1,on\n00:00:02,4.750,420,2,1,29,1,on\n"
                    "# duration_s,2\n# packets,820\n# avg_mbps,4.500\n# lost,2\n# lost_pct,0.243\n# reordered,1\n# keyframes,2\n")
        try:
            self._history(csv)
        finally:
            os.remove(csv)

    def _history(self, csv):
        hist = os.path.join(self.data, "history")
        # 1. a 2 s UDP test on the local page: the app saves it when it ends
        r = self.web_post("/api/start", {"mode": "client", "host": "127.0.0.1", "port": str(self.iperf_port),
                                         "proto": "UDP", "bw": "5M", "time": "2"})
        self.assertEqual(r.get("errors", []), [], r)
        deadline = time.time() + 30
        files = []
        while time.time() < deadline:
            files = [f for f in os.listdir(hist) if f.startswith("iperf_")] if os.path.isdir(hist) else []
            if files:
                break
            time.sleep(0.5)
        self.assertEqual(len(files), 1, "the test was not recorded")
        rec = json.loads(read_bytes(os.path.join(hist, files[0])).decode("utf-8"))
        self.assertEqual(rec["kind"], "iperf")
        self.assertEqual(rec["status"], "done")
        self.assertEqual(rec["params"]["proto"], "UDP")
        self.assertGreaterEqual(len(rec["series"]), 2)
        self.assertIn("-u", rec["cmd"])
        self.assertTrue(any(l.startswith("=== ") for l in rec["lines"]))
        avg = rec["series"][0][2]

        # 2. listed with the others, and shown as text
        st, h = self.get("/api/history")
        kinds = {i["name"]: i for i in h["items"]}
        self.assertIn(files[0], kinds)
        it = kinds[files[0]]
        self.assertEqual((it["kind"], it["proto"], it["bw"]), ("iperf", "UDP", "5M"))
        self.assertIsNotNone(it["avg"])
        self.assertIn(os.path.basename(csv), kinds)
        self.assertEqual(kinds[os.path.basename(csv)]["kind"], "video")
        self.assertEqual(kinds[os.path.basename(csv)]["avg"], 4.5)
        self.assertTrue(all(i["kind"] in ("setup", "iperf", "video") for i in h["items"]))
        self.assertIn("logs", h)  # the old list stays
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request("GET", "/api/log?name=" + files[0])
        text = c.getresponse().read().decode("utf-8")
        self.assertIn("iperf test", text)
        self.assertIn("UDP", text)
        st, _ = self.get("/api/log?name=..%5Cx.log")
        self.assertEqual(st, 400)

        # 3. the run as .txt: the same text
        st, r = self.post("/api/export", {"kind": "txt", "name": files[0]})
        self.assertEqual(st, 200, r)
        self.assertTrue(r["path"].startswith(self.out))
        saved = read_bytes(r["path"]).decode("utf-8-sig").replace("\r\n", "\n")
        self.assertEqual(saved, text.replace("\r\n", "\n"))
        st, r2 = self.post("/api/export", {"kind": "txt", "name": "nothing.log"})
        self.assertEqual(st, 400)

        # 4. everything as .xlsx: 7 sheets, numbers as numbers, the Hebrew labels used
        st, r = self.post("/api/export", {"kind": "xlsx", "lang": "he", "labels": {"Summary": "סיכום"}})
        self.assertEqual(st, 200, r)
        with zipfile.ZipFile(r["path"]) as z:
            self.assertIsNone(z.testzip())
            wb = z.read("xl/workbook.xml").decode("utf-8")
            names = re.findall(r'<sheet name="([^"]+)"', wb)
            self.assertEqual(names, ["סיכום", "Network setups", "Checks", "iperf tests", "iperf intervals", "Video sessions", "Video seconds"])
            tests = z.read("xl/worksheets/sheet4.xml").decode("utf-8")
            self.assertIn("rightToLeft=\"1\"", tests)
            self.assertIn(files[0], tests)
            intervals = z.read("xl/worksheets/sheet5.xml").decode("utf-8")
            vals = [float(v) for v in re.findall(r"<c r=\"E\d+\" s=\"2\"><v>([^<]+)</v>", intervals)]
            self.assertIn(round(avg, 4), [round(v, 4) for v in vals])
            videos = z.read("xl/worksheets/sheet6.xml").decode("utf-8")
            self.assertIn("pc_rx_2000-01-01_000000.csv", videos)
            seconds = z.read("xl/worksheets/sheet7.xml").decode("utf-8")
            self.assertIn("<v>4.75</v>", seconds)
            for i in range(1, 8):
                self.assertIn('state="frozen"', z.read("xl/worksheets/sheet%d.xml" % i).decode("utf-8"))
        # Only exported files can be opened from the window.
        st, _ = self.post("/api/open_path", {"path": r["path"] + ".x"})
        self.assertEqual(st, 404)

    # -------------------------------------------------------------- with the Jetson
    # -------------------------------------------------------------- video
    def test_video_files_and_refusals(self):
        if not self.clip:
            self.skipTest("ffmpeg is missing")
        st, r = self.get("/api/video/files")
        self.assertEqual(st, 200)
        self.assertTrue(r["ffmpeg"])
        f = [x for x in r["files"] if x["name"] == TEST_CLIP]
        self.assertEqual(len(f), 1, r)
        self.assertEqual((f[0]["width"], f[0]["height"], f[0]["codec"]), (320, 240, "h264"))
        self.assertAlmostEqual(f[0]["fps"], 25, delta=0.1)
        self.assertAlmostEqual(f[0]["duration"], 2, delta=0.2)
        size = os.path.getsize(self.clip)
        self.assertEqual(f[0]["size"], size)

        # The file itself, whole and in parts (the <video> element seeks with Range).
        st, ct, data = self.request("GET", "/api/video/source?name=" + TEST_CLIP)
        self.assertEqual((st, ct, len(data)), (200, "video/mp4", size))
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        c.request("GET", "/api/video/source?name=" + TEST_CLIP, headers={"Range": "bytes=100-299"})
        resp = c.getresponse()
        part = resp.read()
        c.close()
        self.assertEqual((resp.status, resp.getheader("Content-Range"), part), (206, "bytes 100-299/%d" % size, data[100:300]))
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        c.request("GET", "/api/video/source?name=" + TEST_CLIP, headers={"Range": "bytes=%d-" % (size + 5)})
        resp = c.getresponse()
        resp.read()
        c.close()
        self.assertEqual(resp.status, 416)
        for name in ("nope.mp4", "..%5C..%5CVERSION", "..%2F..%2FVERSION", "%2E%2E/README.md", ""):
            st, ct, data = self.request("GET", "/api/video/source?name=" + name)
            self.assertEqual(st, 404, name)

        # Values that would reach a command line are checked first.
        good = {"file": TEST_CLIP, "mode": "encode", "codec": "h264", "bitrate": "2M", "size": "source", "port": 15004}
        for change in ({"file": "nope.mp4"}, {"file": "..\\..\\VERSION"}, {"mode": "copy; reboot"}, {"codec": "vp9"}, {"bitrate": "2M; reboot"},
                       {"bitrate": "1"}, {"size": "1x1"}, {"size": "720p; x"}, {"rate": 500}, {"gop": "0"}, {"gop": "1;x"}, {"dscp": 64},
                       {"port": 80}, {"jitter": -1}, {"jitter": 99999}):
            st, r = self.post("/api/video/start", dict(good, **change))
            self.assertEqual(st, 400, change)
            self.assertIn("error", r)
        st, r = self.get("/api/video/state")
        self.assertIn(r["phase"], ("idle", "ended"))

    def video_events(self, stop, out):
        """The "video" events of the stream, until stop is set."""
        s = socket.create_connection(("127.0.0.1", self.port), timeout=0.5)
        s.sendall(("GET /api/events HTTP/1.1\r\nHost: 127.0.0.1:%d\r\n\r\n" % self.port).encode())
        buf = b""
        try:
            while not stop.is_set():
                try:
                    chunk = s.recv(65536)
                except socket.timeout:
                    continue
                if not chunk:
                    break
                buf += chunk
                while b"\n\n" in buf:
                    one, buf = buf.split(b"\n\n", 1)
                    if b"data: " in one:
                        try:
                            e = json.loads(one.split(b"data: ", 1)[1].decode("utf-8"))
                        except ValueError:
                            continue
                        if e.get("type") == "video":
                            out.append(e)
        finally:
            s.close()

    def video_packets(self):
        rows = self.get("/api/video/state")[1].get("rows") or []
        return rows[-1]["packets"] if rows else 0

    def run_video(self, cfg, packets, during=None, extra=None):
        """One session with the local sender, until that many packets arrived (about 70 a second).
        Returns (events, final state, CSV text, the sender's report)."""
        with open(self.sender_cfg, "w") as f:
            json.dump(cfg, f)
        if os.path.isfile(self.sender_report):
            os.remove(self.sender_report)
        port = free_udp_port()
        events, done = [], threading.Event()
        listener = threading.Thread(target=self.video_events, args=(done, events), daemon=True)
        listener.start()
        time.sleep(0.3)
        st, r = self.post("/api/video/start", dict({"file": TEST_CLIP, "mode": "copy", "port": port, "jitter": 100}, **(extra or {})))
        self.assertEqual(st, 200, r)
        self.assertIn(r["phase"], ("starting", "running"))
        csv = None
        try:
            end = time.time() + 40
            while time.time() < end and self.video_packets() < packets:
                if during and self.video_packets() >= 200:
                    during(port)
                    during = None
                time.sleep(0.25)
            self.assertGreaterEqual(self.video_packets(), packets, self.get("/api/video/state")[1])
            done.set()
            listener.join()
            st, r = self.post("/api/video/stop")
            self.assertEqual(st, 200)
            state = None
            for _ in range(100):
                st, state = self.get("/api/video/state")
                if state["phase"] == "ended":
                    break
                time.sleep(0.1)
            self.assertEqual(state["phase"], "ended", state)
            csv = os.path.join(PC_VIDEO_LOGS, state["csv"])
            with open(csv, encoding="utf-8") as f:
                text = f.read()
            with open(self.sender_report) as f:
                report = json.load(f)
            # the port is free again
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.bind(("0.0.0.0", port))
            s.close()
            return events, state, text, report
        finally:
            done.set()
            self.post("/api/video/stop")
            for _ in range(60):
                if self.get("/api/video/state")[1]["phase"] in ("idle", "ended"):
                    break
                time.sleep(0.1)
            name = self.get("/api/video/state")[1].get("csv")
            self.last_video_csv = name
            if name and os.path.isfile(os.path.join(PC_VIDEO_LOGS, name)):
                os.remove(os.path.join(PC_VIDEO_LOGS, name))

    @staticmethod
    def csv_summary(text):
        return dict(l[2:].split(",", 1) for l in text.splitlines() if l.startswith("# ") and "," in l)

    def test_video_session(self):
        if not self.clip:
            self.skipTest("ffmpeg is missing")
        seen = {}

        def during(port):
            # A second session is refused while this one runs; the window's picture arrives as JPEGs.
            st, r = self.post("/api/video/start", {"file": TEST_CLIP, "mode": "copy", "port": free_udp_port()})
            seen["second"] = st
            c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
            c.request("GET", "/api/video/stream")
            resp = c.getresponse()
            seen["stream"] = (resp.status, resp.getheader("Content-Type"))
            seen["bytes"] = resp.read(40000)
            c.close()
            st, r = self.get("/api/history")
            seen["history"] = [x["name"] for x in r["items"] if x["kind"] == "video"]
            st, r = self.get("/api/info")
            seen["info"] = r["video"]["phase"]

        events, state, text, report = self.run_video({}, 520, during)
        self.assertIsNone(state["error"], state)
        self.assertEqual(state["steps"], {"file": "skip", "receiver": "done", "sender": "done", "picture": "done"})
        self.assertEqual(seen["second"], 409)
        self.assertEqual(seen["stream"][0], 200)
        self.assertTrue(seen["stream"][1].startswith("multipart/x-mixed-replace"), seen["stream"])
        self.assertGreaterEqual(seen["bytes"].count(b"\xff\xd8\xff"), 2, "JPEG pictures in the stream")
        self.assertIn(b"Content-Type: image/jpeg", seen["bytes"])
        self.assertEqual(seen["info"], "running")
        self.assertIn(self.last_video_csv, seen["history"])

        # One "sec" event a second, and the state on its way: starting -> running -> ended.
        secs = [e["s"] for e in events if e["ev"] == "sec"]
        phases = [e["state"]["phase"] for e in events if e["ev"] == "state"]
        self.assertGreaterEqual(len(secs), 6, len(secs))
        self.assertIn("starting", phases)
        self.assertIn("running", phases)
        self.assertEqual([s["n"] for s in secs], list(range(secs[0]["n"], secs[0]["n"] + len(secs))))
        good = [s for s in secs if s["input"] and s["shown_fps"] >= 15]
        self.assertGreaterEqual(len(good), 3, secs)
        for s in good:
            self.assertGreater(s["in_mbps"], 0.1)
            self.assertTrue(18 <= s["fps"] <= 32, s)
            self.assertEqual(s["lost"], 0)
            self.assertIsNotNone(s["jitter_ms"])
            self.assertTrue(0 <= s["jitter_ms"] < 100, s)
            # shown here after it was sent there: the jitter buffer (100 ms) and the decoder, on one machine
            # both need the sender's first report and clock answer (after 1 s): the picture may come before them
            if s is good[0] and (s["delay_ms"] is None or s["net_ms"] is None):
                continue
            self.assertTrue(50 <= s["delay_ms"] <= 1500, s)
            self.assertTrue(-20 <= s["net_ms"] <= 200, s)
            self.assertGreaterEqual(s["delay_max_ms"], s["delay_ms"])
            self.assertEqual(s["tx"]["cpu_pct"], 12.5)
            self.assertFalse(s["frozen"])
        self.assertTrue(any(s["pos"] is not None and 0 <= s["pos"] <= 4.2 for s in good), good)
        self.assertEqual(sum(s["freezes"] for s in good[1:]), 0)

        # The session file for History: the old columns first, then the new ones, and the summary.
        lines = text.splitlines()
        self.assertEqual(lines[0], "# side,pc_rx")
        header = [l for l in lines if l.startswith("time,")][0]
        self.assertEqual(header, "time,in_mbps,pkt_s,lost,reorder,fps,keyframes,video,shown_fps,jitter_ms,net_ms,delay_ms,delay_max_ms,freezes,freeze_ms,dec_err,damaged,other_stream")
        rows = [l.split(",") for l in lines if l and l[0].isdigit()]
        self.assertGreaterEqual(len(rows), 6)
        self.assertTrue(all(len(r) == 18 for r in rows), rows)
        summary = self.csv_summary(text)
        self.assertEqual(summary["file"], TEST_CLIP)
        self.assertEqual(summary["lost"], "0")
        self.assertEqual(summary["reordered"], "0")
        self.assertEqual(summary["damaged"], "0")             # a clean stream: no false alarms
        self.assertEqual(int(summary["packets"]), report["sent"])
        self.assertAlmostEqual(int(summary["frames"]), report["frames"], delta=2)
        self.assertGreater(int(summary["frames_shown"]), 60)
        self.assertGreater(float(summary["avg_end_to_end_ms"]), 0)
        self.assertIn("duration_s", summary)

    def test_video_counts_loss_and_reorder(self):
        """Of every 50 packets the sender drops one and swaps two: the counters must say exactly that."""
        if not self.clip:
            self.skipTest("ffmpeg is missing")
        events, state, text, report = self.run_video({"drop_at": 10, "swap_at": 30}, 400)
        self.assertIsNone(state["error"], state)
        self.assertGreaterEqual(report["dropped"], 5, report)
        self.assertGreaterEqual(report["swapped"], 5, report)
        summary = self.csv_summary(text)
        self.assertEqual(int(summary["packets"]), report["sent"])
        self.assertEqual(int(summary["lost"]), report["dropped"])
        self.assertEqual(int(summary["reordered"]), report["swapped"])
        self.assertEqual(summary["late"], "0")          # each came one packet late: well inside the jitter buffer
        self.assertEqual(summary["duplicates"], "0")
        secs = [e["s"] for e in events if e["ev"] == "sec"]
        self.assertEqual(secs[-1]["lost_total"], sum(s["lost"] for s in secs) + (secs[0]["lost_total"] - secs[0]["lost"]))
        self.assertGreater(secs[-1]["lost_pct"], 1.0)
        self.assertLess(secs[-1]["lost_pct"], 3.5)

    def test_video_counts_damaged_packets(self):
        """Of every 50 packets the sender cuts one short and breaks the MPEG-TS start of another: they arrive, so
        nothing is lost, but each must be counted as damaged, and nothing else."""
        if not self.clip:
            self.skipTest("ffmpeg is missing")
        events, state, text, report = self.run_video({"cut_at": 15, "flip_at": 35}, 400)
        self.assertIsNone(state["error"], state)
        self.assertGreaterEqual(report["cut"], 5, report)
        self.assertGreaterEqual(report["flipped"], 5, report)
        summary = self.csv_summary(text)
        self.assertEqual(summary["lost"], "0")
        self.assertEqual(int(summary["damaged_bad_size"]), report["cut"])
        self.assertEqual(int(summary["damaged_ts_sync"]), report["flipped"])
        self.assertEqual(int(summary["damaged"]), report["cut"] + report["flipped"])
        self.assertEqual(summary["damaged_ts_continuity"], "0")
        secs = [e["s"] for e in events if e["ev"] == "sec"]
        self.assertGreater(secs[-1]["damaged_total"], 0)
        self.assertIn("damaged", text.splitlines()[[i for i, l in enumerate(text.splitlines()) if l.startswith("time,")][0]])

    def test_video_ignores_another_stream(self):
        """A second sender on the port (as when an earlier session's sender still runs on the Jetson): its packets
        must be counted apart, kept away from the decoder, and leave the session's counters alone."""
        if not self.clip:
            self.skipTest("ffmpeg is missing")
        intruder = {"sent": 0}

        def send_other(port):
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            ts = bytes([0x47, 0x41, 0x00, 0x10]) + bytes(184)
            for i in range(300):
                seq = (40000 + i) & 0xFFFF
                head = bytes([0x80, 33, seq >> 8, seq & 0xFF]) + (i * 3600).to_bytes(4, "big") + bytes([0x12, 0x34, 0x56, 0x78])
                body = b"".join(ts[:3] + bytes([0x10 | ((i * 7 + k) & 15)]) + ts[4:] for k in range(7))
                s.sendto(head + body, ("127.0.0.1", port))
                intruder["sent"] += 1
                time.sleep(0.01)
            s.close()

        def during(port):
            threading.Thread(target=send_other, args=(port,), daemon=True).start()

        events, state, text, report = self.run_video({}, 600, during)
        self.assertIsNone(state["error"], state)
        self.assertEqual(intruder["sent"], 300)
        summary = self.csv_summary(text)
        self.assertEqual(int(summary["other_stream_packets"]), 300)
        self.assertEqual(int(summary["packets"]), report["sent"])
        for k in ("lost", "reordered", "restarts", "duplicates", "damaged"):
            self.assertEqual(summary[k], "0", k)
        warns = [e.get("warn") or "" for e in events if e["ev"] == "sec"]
        self.assertTrue(any(w.startswith("Packets of another video stream") for w in warns), warns)
        self.assertEqual(sum(e["s"]["other"] for e in events if e["ev"] == "sec"), 300)

    def test_video_small_packets(self):
        """Packet size 3 x 188: the sender is told so, every packet is 576 bytes, and the picture still comes."""
        if not self.clip:
            self.skipTest("ffmpeg is missing")
        st, r = self.post("/api/video/start", {"file": TEST_CLIP, "mode": "copy", "port": free_udp_port(), "tsPerPacket": 8})
        self.assertEqual(st, 400, r)
        events, state, text, report = self.run_video({}, 500, extra={"tsPerPacket": 3})
        self.assertIsNone(state["error"], state)
        self.assertEqual(state["params"]["packetBytes"], 576)
        summary = self.csv_summary(text)
        self.assertEqual(summary["packet_bytes"], "576")
        self.assertAlmostEqual(float(summary["mb"]) * 1e6 / int(summary["packets"]), 576, delta=2)
        for k in ("lost", "damaged", "restarts"):
            self.assertEqual(summary[k], "0", k)
        self.assertGreater(int(summary["frames_shown"]), 60)

    def test_video_paced(self):
        """Pacing 2x of 600k: the sender is told the rate with the packet headers, sends through the pacing,
        and nothing is lost, damaged or dropped by the pacing on the way."""
        if not self.clip:
            self.skipTest("ffmpeg is missing")
        for bad in (7, 1, "x"):
            st, r = self.post("/api/video/start", {"file": TEST_CLIP, "mode": "copy", "port": free_udp_port(), "pace": bad})
            self.assertEqual(st, 400, (bad, r))
        events, state, text, report = self.run_video({}, 500, extra={"mode": "encode", "bitrate": "600k", "pace": 2})
        self.assertIsNone(state["error"], state)
        kbps = state["params"]["paceKbps"]
        self.assertEqual(kbps, 1264)                     # 600k x 2 x (40 + 1316) / 1288, rounded up
        self.assertEqual(report["pace_kbps"], kbps)
        self.assertEqual(report["pace_drop"], 0)
        summary = self.csv_summary(text)
        self.assertEqual(summary["pace_kbps"], str(kbps))
        self.assertEqual(summary["pace_drop"], "0")
        for k in ("lost", "damaged", "restarts"):
            self.assertEqual(summary[k], "0", k)
        self.assertGreater(int(summary["frames_shown"]), 60)
        self.assertTrue(any((r.get("tx") or {}).get("pace_ms") is not None for r in state.get("rows") or []), "no pace_ms from the sender")

    def test_video_original_as_sent(self):
        """Re-encoding: before the stream starts the sender encodes one pass, the app converts it and the Original window
        gets it (by its key); the next session with the same values uses the kept copy. As is: the original is the file."""
        if not self.clip:
            self.skipTest("ffmpeg is missing")
        enc = {"mode": "encode", "codec": "h264", "bitrate": "600k", "gop": 1}
        events, state, text, report = self.run_video({}, 300, extra=enc)
        self.assertIsNone(state["error"], state)
        p = state["params"]
        self.assertEqual(p["original"], "sent", p)
        self.assertRegex(p["sentCopy"], "^[0-9a-f]{20}$")
        self.assertIsNone(p["originalNote"])
        self.assertTrue(any("copy as sent" in (l.get("t") or "") for l in state.get("lines") or []), state.get("lines"))
        self.assertEqual(self.csv_summary(text)["original"], "as sent")
        st, ct, body = self.request("GET", "/api/video/source?sent=" + p["sentCopy"])
        self.assertEqual(st, 200)
        self.assertIn(b"ftyp", body[:64])
        self.assertGreater(len(body), 5000)
        for bad in ("../x", "0" * 20, "zz"):
            self.assertEqual(self.request("GET", "/api/video/source?sent=" + bad)[0], 404, bad)
        copy = os.path.join(self.data, "sent", p["sentCopy"] + ".mp4")
        made = os.path.getmtime(copy)
        events, state, text, report = self.run_video({}, 200, extra=enc)
        self.assertEqual(state["params"]["sentCopy"], p["sentCopy"])
        self.assertEqual(os.path.getmtime(copy), made)               # kept, not made again
        self.assertFalse(any("Encoding a copy" in (l.get("t") or "") for l in state.get("lines") or []))
        events, state, text, report = self.run_video({}, 200)
        self.assertEqual(state["params"]["original"], "file")
        self.assertIsNone(state["params"]["sentCopy"])

    def wait_link_check(self):
        for _ in range(300):
            st, state = self.get("/api/linkcheck/state")
            if state["phase"] == "ended":
                return state
            time.sleep(0.1)
        self.fail("the link check did not end: %s" % state)

    def test_link_check(self):
        """udp_check.py changes, cuts and drops packets on purpose; the app must find exactly those, per size."""
        for bad in ({"sizes": "8,200"}, {"sizes": "200;calc"}, {"count": 5}, {"rate": 0}, {"port": 80}):
            st, r = self.post("/api/linkcheck/start", bad)
            self.assertEqual(st, 400, (bad, r))
        port = free_udp_port()
        st, r = self.post("/api/linkcheck/start", {"port": port, "count": 50, "rate": 500, "sizes": "200,1328,2000"})
        self.assertEqual(st, 200, r)
        st, r2 = self.post("/api/linkcheck/start", {"port": port})
        self.assertEqual(st, 409, r2)
        state = self.wait_link_check()
        self.assertIsNone(state["error"], state)
        self.assertEqual([row["size"] for row in state["rows"]], [200, 1328, 2000])
        for row in state["rows"]:
            planted = row["planted"]
            self.assertEqual(row["sent"], 50, row)
            self.assertEqual(row["changed"], planted["changed"], row)
            self.assertEqual(row["cut"], planted["cut"], row)
            self.assertEqual(row["lost"], planted["dropped"], row)
            self.assertEqual(row["whole"], 50 - planted["changed"] - planted["cut"] - planted["dropped"], row)
        self.assertEqual(state["totals"]["duplicates"], 0)
        self.assertEqual(state["totals"]["unrecognized"], 0)
        # the port is free again
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.bind(("0.0.0.0", port))
        s.close()

    def test_preview_with_jetson(self):
        mgmt = json.loads(read_bytes(PROFILES))["management"]["jetson"]
        try:
            socket.create_connection((mgmt, 22), timeout=2).close()
        except OSError:
            self.skipTest("the Jetson does not answer at %s (no direct cable)" % mgmt)
        st, r = self.post("/api/setup", {"profile": "lan", "dryRun": True})
        self.assertEqual(st, 200, r)
        job = r["job"]["id"]
        deadline = time.time() + 90
        while time.time() < deadline:
            st, info = self.get("/api/info")
            if info["job"]["id"] == job and not info["job"]["running"]:
                break
            time.sleep(1)
        evs = info["job"]["events"]
        types = [e["type"] for e in evs]
        self.assertEqual(info["job"]["exitCode"], 0, [e.get("t") for e in evs if e["type"] == "log"][-15:])
        self.assertEqual([e["n"] for e in evs if e["type"] == "step"], [1, 2, 3])
        for t in ("connected", "state", "decided", "diff", "dryrun", "end"):
            self.assertIn(t, types)
        self.assertEqual(sum(1 for t in types if t == "diff"), 2)


class Pacing(unittest.TestCase):
    """video_stream/jetson/pacer.py on its own: a burst leaves spread at the rate, in order, and a full queue drops."""

    def setUp(self):
        sys.path.insert(0, os.path.join(REPO, "video_stream", "jetson"))
        from pacer import Pacer
        self.Pacer = Pacer
        self.rx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.rx.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 8 << 20)
        self.rx.bind(("127.0.0.1", 0))
        self.rx.settimeout(0.5)
        self.arrived = []
        self.t0 = time.monotonic()
        self.th = threading.Thread(target=self._receive, daemon=True)
        self.th.start()

    def tearDown(self):
        self.th.join()
        self.rx.close()

    def _receive(self):
        while True:
            try:
                d = self.rx.recv(4096)
            except socket.timeout:
                return
            self.arrived.append((time.monotonic() - self.t0, d[0]))

    def test_burst_is_spread(self):
        kbps, n = 2000, 60
        p = self.Pacer("127.0.0.1", self.rx.getsockname()[1], kbps, burst_bytes=2 * 1168)
        for i in range(n):                       # one burst, like the first keyframe of a pass
            self.assertTrue(p.put(bytes([i]) * 1140))
        self.th.join()
        p.close()
        self.assertEqual([b for _, b in self.arrived], list(range(n)))
        took = self.arrived[-1][0] - self.arrived[0][0]
        self.assertAlmostEqual(took, n * 1168 * 8 / (kbps * 1000.0), delta=0.08)
        most = max(sum(1 for t, _ in self.arrived if a <= t < a + 0.05) for a, _ in self.arrived)
        self.assertLessEqual(most, 20)           # 50 ms at 2 Mb/s is 11 packets; sleeps on Windows are coarse

    def test_full_queue_drops(self):
        p = self.Pacer("127.0.0.1", self.rx.getsockname()[1], 1000, max_queue_ms=100)
        took = [p.put(b"x" * 1140) for _ in range(50)]
        self.th.join()
        p.close()
        self.assertGreater(p.dropped, 30)
        self.assertEqual(took.count(False), p.dropped)
        self.assertEqual(len(self.arrived), took.count(True))


if __name__ == "__main__":
    unittest.main(verbosity=2)
