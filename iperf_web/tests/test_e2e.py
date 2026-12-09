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
import re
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
    """A port free for both TCP and UDP. Windows (Hyper-V/WSL) reserves some port ranges for UDP
    only; iperf3 UDP tests on such a port fail with 'unable to start stream listener'."""
    for _ in range(50):
        t = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        t.bind(("127.0.0.1", 0))
        port = t.getsockname()[1]
        u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            u.bind(("127.0.0.1", port))
            return port
        except OSError:
            continue
        finally:
            u.close()
            t.close()
    raise RuntimeError("no port free for both TCP and UDP")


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

    # ---- the page must work in the Jetson's own browser (Chromium 85, from 2020) ----
    def test_page_has_no_features_missing_in_chromium85(self):
        page = self.m.PAGE
        too_new = {
            ":has(": "CSS :has() needs Chromium 105",
            ":is(": "CSS :is() needs Chromium 88",
            ":where(": "CSS :where() needs Chromium 88",
            ":focus-visible": "CSS :focus-visible needs Chromium 86",
            "inset:": "CSS inset needs Chromium 87",
            "aspect-ratio": "CSS aspect-ratio needs Chromium 88",
            "??": "JS ?? is not in old Chromium builds without flags",
            "?.": "JS ?. is not in old Chromium builds without flags",
            "replaceChildren": "JS replaceChildren needs Chromium 86",
            "structuredClone": "JS structuredClone needs Chromium 98",
            ".at(": "JS Array.at needs Chromium 92",
        }
        for needle, why in too_new.items():
            self.assertNotIn(needle, page, why)

    def test_radio_selectors_are_marked_without_has(self):
        # Every radio in a .seg group comes right before its <label for=...>, and the
        # selected option is styled with "input:checked + label".
        page = self.m.PAGE
        self.assertIn(".seg input:checked + label{", page)
        groups = {"mode": ["client", "server"], "proto": ["TCP", "UDP"], "cols": ["1", "2", "3"]}
        for name, values in groups.items():
            for value in values:
                m = re.search(r'<input type="radio" name="%s" value="%s" id="([\w-]+)"[^>]*>\s*<label for="([\w-]+)"'
                              % (name, re.escape(value)), page)
                self.assertIsNotNone(m, "%s=%s: radio must be followed by its label" % (name, value))
                self.assertEqual(m.group(1), m.group(2), "%s=%s: label 'for' does not match the radio id"
                                 % (name, value))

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
        lines = (st or {}).get("lines", [])
        log = "\n".join("%s %s" % (l[0], l[1]) for l in lines[-25:])
        self.fail("test did not finish (status %s, run_id %s, %d log lines). Last output:\n%s"
                  % (st and st["status"], st and st["run_id"], len(lines), log))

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

    def test_8_set_server_ip(self):
        # start_server.bat sets the page's Server IP for the current network profile.
        before = self.get("/api/info")["params"]
        r = self.post("/api/params", {"host": "172.25.1.10", "not_a_setting": "x"})
        self.assertTrue(r["ok"])
        after = self.get("/api/info")["params"]
        self.assertEqual(after["host"], "172.25.1.10")
        self.assertNotIn("not_a_setting", after)
        for k in ("proto", "port", "time", "mode"):
            self.assertEqual(after[k], before[k], k)
        with open(os.path.join(self.home, ".iperf_web.json")) as f:
            self.assertEqual(json.load(f)["host"], "172.25.1.10")


# --------------------------------------------------------------------------
# The page in the Jetson's real browser (Chromium 85), over SSH
# --------------------------------------------------------------------------

JETSON = os.environ.get("IPERF_TEST_JETSON", "jetson")   # SSH alias (video_stream\windows\setup_ssh.bat)
SSH_OPTS = ["-o", "BatchMode=yes", "-o", "ConnectTimeout=4", "-o", "LogLevel=ERROR"]

SELFTEST_HEAD = """<script>window.__errs = [];
window.addEventListener("error", function (e) { window.__errs.push(String(e.message)); });</script>"""

# Runs inside the page: reads the computed colors of the selected and unselected options.
SELFTEST_BODY = """<script>
setTimeout(function () {
  var r = {errors: window.__errs};
  function radio(name, value) { return document.querySelector('input[name="' + name + '"][value="' + value + '"]'); }
  function bg(name, value) {   // background of the label the user sees for this option
    var inp = radio(name, value);
    if (!inp) return "missing";
    var lab = (inp.id && document.querySelector('label[for="' + inp.id + '"]')) || inp.closest("label");
    return lab ? getComputedStyle(lab).backgroundColor : "missing";
  }
  try {
    r.mode = [bg("mode", "client"), bg("mode", "server")];
    r.proto = [bg("proto", "TCP"), bg("proto", "UDP")];
    r.cols = [bg("cols", "1"), bg("cols", "2")];
    radio("proto", "UDP").click();
    r.proto_after_click = [bg("proto", "UDP"), bg("proto", "TCP")];
    radio("mode", "server").click();
    r.mode_after_click = [bg("mode", "server"), bg("mode", "client")];
    r.charts = document.querySelectorAll("#charts .chart").length;
    r.body_light = getComputedStyle(document.body).backgroundColor;
    document.getElementById("theme").click();   // auto -> light
    document.getElementById("theme").click();   // light -> dark
    r.theme = document.documentElement.getAttribute("data-theme");
    r.body_dark = getComputedStyle(document.body).backgroundColor;
    r.mode_dark = [bg("mode", "server"), bg("mode", "client")];
  } catch (e) {
    r.errors.push("self-test: " + e.message);
  }
  document.body.setAttribute("data-selftest", JSON.stringify(r));
}, 800);
</script>"""


def ssh(cmd, timeout=90):
    return subprocess.run(["ssh"] + SSH_OPTS + [JETSON, cmd], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          encoding="utf-8", errors="replace", timeout=timeout)


def management_address():
    """The Jetson's management address on the direct cable (network_profiles.json), present in every profile."""
    try:
        with open(os.path.join(HERE, "..", "windows", "network_profiles.json"), encoding="utf-8") as f:
            return json.load(f)["management"]["jetson"]
    except Exception:
        return "10.99.0.2"


def jetson_chromium():
    # The alias points to the LAN address. When the PC is set to another profile (RF), the Jetson still
    # answers at the management address, like setup_network.bat uses it.
    for extra in ([], ["-o", "HostName=" + management_address(), "-o", "StrictHostKeyChecking=accept-new"]):
        try:
            r = subprocess.run(["ssh"] + SSH_OPTS + extra + [JETSON, "command -v chromium-browser"],
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                               encoding="utf-8", errors="replace", timeout=15)
        except Exception:
            continue
        if r.returncode == 0 and r.stdout.strip():
            SSH_OPTS.extend(extra)   # ssh() and scp use the address that answered
            return r.stdout.strip()
    return ""


@unittest.skipUnless(shutil.which("ssh") and jetson_chromium(), "Jetson not reachable over SSH (alias '%s', also tried %s)" % (JETSON, management_address()))
class TestJetsonBrowser(unittest.TestCase):
    """The selected option must be visibly marked in the Jetson's own Chromium."""

    @classmethod
    def setUpClass(cls):
        import html as htmllib
        m = load_module(SCRIPT, "iperf_web_jetson_browser")
        page = m.PAGE.replace("<head>", "<head>\n" + SELFTEST_HEAD, 1).replace("</body>", SELFTEST_BODY + "\n</body>", 1)
        tmp = tempfile.mkdtemp()
        try:
            local = os.path.join(tmp, "iperf_selftest.html")
            with open(local, "w", encoding="utf-8", newline="\n") as f:
                f.write(page)
            subprocess.run(["scp", "-q"] + SSH_OPTS + [local, "%s:/tmp/iperf_selftest.html" % JETSON],
                           check=True, timeout=60)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        r = ssh("rm -rf /tmp/iperf_selftest_prof; chromium-browser --version; "
                "timeout 60 chromium-browser --headless --disable-gpu --user-data-dir=/tmp/iperf_selftest_prof "
                "--window-size=1280,900 --virtual-time-budget=5000 --dump-dom file:///tmp/iperf_selftest.html "
                "2>/dev/null; rm -rf /tmp/iperf_selftest_prof /tmp/iperf_selftest.html")
        cls.browser = r.stdout.splitlines()[0] if r.stdout else ""
        found = re.search(r'data-selftest="([^"]*)"', r.stdout)
        if not found:
            raise AssertionError("the page self-test did not run in %s:\n%s" % (cls.browser, r.stdout[-1500:]))
        cls.result = json.loads(htmllib.unescape(found.group(1)))

    def assertMarked(self, key):
        self.assertIn(key, self.result, "the self-test stopped early: %s" % self.result.get("errors"))
        selected, other = self.result[key]
        self.assertNotIn("missing", (selected, other), "%s: label not found" % key)
        self.assertNotEqual(selected, other, "%s: the selected option looks the same as the other one in %s"
                            % (key, self.browser))

    def test_no_js_errors(self):
        self.assertEqual(self.result["errors"], [], self.browser)

    def test_charts_rendered(self):
        self.assertEqual(self.result["charts"], 1)

    def test_client_server_marked(self):
        self.assertMarked("mode")
        self.assertMarked("mode_after_click")

    def test_tcp_udp_marked(self):
        self.assertMarked("proto")
        self.assertMarked("proto_after_click")

    def test_per_row_marked(self):
        self.assertMarked("cols")

    def test_dark_mode(self):
        self.assertEqual(self.result["theme"], "dark")
        self.assertNotEqual(self.result["body_light"], self.result["body_dark"])
        self.assertMarked("mode_dark")


if __name__ == "__main__":
    unittest.main(verbosity=2)
