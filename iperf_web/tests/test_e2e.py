#!/usr/bin/env python3
"""
End-to-end tests for iperf_web.

They start a real iperf3 server and a real iperf_web.py on 127.0.0.1 (free
ports), run TCP and UDP tests through the web API, and check the results the
page gets. A temporary home folder is used, so ~/.iperf_web.json is not touched.

    python iperf_web/tests/test_e2e.py          (Windows or Linux, Python 3.6+)

Only the standard library is used. iperf3 is taken from PATH, or on Windows
from iperf_web/windows/iperf3.exe.
"""

import importlib.util
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
WEB_DIR = os.path.normpath(os.path.join(HERE, "..", "jetson"))
SCRIPT = os.path.join(WEB_DIR, "iperf_web.py")
REPO = os.path.normpath(os.path.join(HERE, "..", ".."))
IS_WIN = os.name == "nt"


def load_module(path, name="iperf_web_under_test"):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def find_iperf3():
    found = shutil.which("iperf3")
    if found:
        return found
    local = os.path.join(HERE, "..", "windows", "iperf3.exe")
    return os.path.normpath(local) if IS_WIN and os.path.isfile(local) else ""


def repo_version():
    with open(os.path.join(REPO, "VERSION")) as f:
        return f.readline().strip()


# --------------------------------------------------------------------------
# Unit-level checks (no processes)
# --------------------------------------------------------------------------

class TestUnits(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = load_module(SCRIPT)

    def test_version_from_repo(self):
        v = self.m.app_version()
        self.assertEqual(v["version"], repo_version())
        self.assertTrue(v["dev"])

    def test_version_from_deploy_marker(self):
        # On the Jetson the deploy script writes .deployed_version next to the script.
        tmp = tempfile.mkdtemp()
        try:
            shutil.copy(SCRIPT, tmp)
            with open(os.path.join(tmp, ".deployed_version"), "w") as f:
                f.write("version=9.8.7\ncommit=abc1234\nchanges=uncommitted\n")
            m2 = load_module(os.path.join(tmp, "iperf_web.py"), "iperf_web_marker")
            self.assertEqual(m2.app_version(), {"version": "9.8.7", "commit": "abc1234",
                                                "changes": "uncommitted", "dev": False})
            self.assertEqual(m2.Handler.server_version, "iperf-web/9.8.7")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_retransmits_per_interval(self):
        # Linux iperf3 sender output (the Windows 3.1.3 build has no Retr column).
        s = self.m.Session("", "test", False)
        s.run_params = dict(self.m.DEFAULTS)
        s.run_id = 1
        for line in ["[  4]   0.00-1.00   sec  11.2 MBytes  94.0 Mbits/sec    3   85.5 KBytes",
                     "[  6]   0.00-1.00   sec  11.2 MBytes  94.0 Mbits/sec    2   85.5 KBytes",
                     "[SUM]   0.00-1.00   sec  22.4 MBytes   188 Mbits/sec    5",
                     "[  4]   1.00-2.00   sec  11.2 MBytes  94.0 Mbits/sec    0   85.5 KBytes"]:
            s.on_line(1, line)
        series = s.series()
        self.assertEqual([p[7] for p in series], [5, 0])
        self.assertEqual(series[0][2], 188.0)
        self.assertEqual(s.stats(series)["retr"], "5")

    def test_no_retransmits_is_null(self):
        s = self.m.Session("", "test", False)
        s.run_params = dict(self.m.DEFAULTS)
        s.run_id = 1
        s.on_line(1, "[  4]   0.00-1.00   sec  1.19 MBytes  10.0 Mbits/sec  0.050 ms  0/863 (0%)")
        self.assertIsNone(s.series()[0][7])


# --------------------------------------------------------------------------
# End-to-end: real iperf3 + real web server
# --------------------------------------------------------------------------

@unittest.skipUnless(find_iperf3(), "iperf3 not found")
class TestEndToEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.home = tempfile.mkdtemp()
        env = dict(os.environ, HOME=cls.home, USERPROFILE=cls.home)
        cls.iperf = find_iperf3()
        cls.iperf_port = free_port()
        cls.web_port = free_port()
        flags = {"creationflags": 0x08000000} if IS_WIN else {}
        cls.iperf_srv = subprocess.Popen([cls.iperf, "-s", "-B", "127.0.0.1", "-p", str(cls.iperf_port)],
                                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **flags)
        cls.web = subprocess.Popen([sys.executable, SCRIPT, "--bind", "127.0.0.1", "--port", str(cls.web_port),
                                    "--iperf", cls.iperf],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env, **flags)
        cls.base = "http://127.0.0.1:%d" % cls.web_port
        deadline = time.time() + 15
        while True:
            try:
                cls.get("/api/info")
                break
            except Exception:
                if time.time() > deadline or cls.web.poll() is not None:
                    cls.tearDownClass()
                    raise RuntimeError("iperf_web.py did not start")
                time.sleep(0.2)
        time.sleep(0.5)  # let iperf3 -s start listening

    @classmethod
    def tearDownClass(cls):
        for p in (getattr(cls, "web", None), getattr(cls, "iperf_srv", None)):
            if p and p.poll() is None:
                p.kill()
                p.wait()
        shutil.rmtree(getattr(cls, "home", ""), ignore_errors=True)

    @classmethod
    def get(cls, path, raw=False):
        with urllib.request.urlopen(cls.base + path, timeout=5) as r:
            body = r.read().decode("utf-8")
        return body if raw else json.loads(body)

    @classmethod
    def post(cls, path, data):
        req = urllib.request.Request(cls.base + path, data=json.dumps(data).encode("utf-8"),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=5) as r:
            return json.loads(r.read().decode("utf-8"))

    def run_test(self, **params):
        p = {"mode": "client", "host": "127.0.0.1", "port": str(self.iperf_port), "time": "3", "interval": "1"}
        p.update(params)
        r = self.post("/api/start", p)
        self.assertTrue(r["ok"], r["errors"])
        deadline = time.time() + 30
        st = None
        while time.time() < deadline:
            time.sleep(0.5)
            st = self.get("/api/state?since=0&epoch=")
            if st["status"] == "idle" and st["final"]:
                return st
        self.fail("test did not finish: %s" % (st and st["status"]))

    # ---- page and info ----
    def test_1_info(self):
        info = self.get("/api/info")
        self.assertEqual(info["app_version"]["version"], repo_version())
        self.assertTrue(info["app_version"]["dev"])
        self.assertIn("iperf", info["version"])

    def test_2_page(self):
        page = self.get("/", raw=True)
        for needle in ['id="theme"', 'id="ver"', 'id="addchart"', 'id="addtype"', 'id="colsctl"',
                       'id="charts"', 'id="chartsempty"', "iperf_web.theme", "iperf_web.charts",
                       "connects and runs the test", "waits for a client",
                       "max throughput, retransmits", "fixed rate, loss &amp; jitter",
                       "tcp_retransmits", "color-scheme:dark"]:
            self.assertIn(needle, page)
        for key in ("bw:", "loss:", "jitter:", "lost:", "retr:"):
            self.assertIn(key, page.split("const CHART_TYPES")[1].split("};")[0])

    def test_3_preview(self):
        r = self.post("/api/preview", {"mode": "client", "host": "127.0.0.1", "proto": "UDP", "bw": "14M"})
        self.assertEqual(r["errors"], [])
        self.assertIn("-u", r["cmd"])
        self.assertIn("-b 14M", r["cmd"])

    # ---- real runs ----
    def test_4_tcp(self):
        st = self.run_test(proto="TCP")
        s = st["series"]
        self.assertGreaterEqual(len(s), 2)
        for p in s:
            self.assertEqual(len(p), 8)          # start,end,bw,loss,jitter,lost,total,retr
            self.assertGreater(p[2], 0)
            self.assertIsNone(p[3])              # no loss in TCP
        self.assertNotEqual(st["stats"]["avg"], "—")
        self.assertTrue(st["final"])

    def test_5_udp_with_server_output(self):
        st = self.run_test(proto="UDP", bw="10M", server_output=True)
        s = st["series"]
        self.assertGreaterEqual(len(s), 2)
        self.assertTrue(any(p[3] is not None for p in s), "no loss values in the series")
        self.assertTrue(any(p[4] is not None for p in s), "no jitter values in the series")
        for p in s:
            self.assertAlmostEqual(p[2], 10.0, delta=3.0)
        self.assertIn("Loss:", st["final"])
        self.assertNotEqual(st["stats"]["loss"], "—")
        self.assertNotEqual(st["stats"]["jitter"], "—")

    def test_6_settings_saved_in_temp_home(self):
        saved = os.path.join(self.home, ".iperf_web.json")
        self.assertTrue(os.path.isfile(saved))
        with open(saved) as f:
            self.assertEqual(json.load(f)["host"], "127.0.0.1")

    def test_7_stop_endless(self):
        r = self.post("/api/start", {"mode": "client", "host": "127.0.0.1", "port": str(self.iperf_port),
                                     "proto": "TCP", "time": "0"})
        self.assertTrue(r["ok"], r["errors"])
        time.sleep(2.5)
        self.assertEqual(self.get("/api/state?since=0&epoch=")["status"], "running")
        self.post("/api/stop", {})
        deadline = time.time() + 10
        while time.time() < deadline:
            time.sleep(0.5)
            if self.get("/api/state?since=0&epoch=")["status"] == "idle":
                return
        self.fail("Stop did not end the endless test")


if __name__ == "__main__":
    unittest.main(verbosity=2)
