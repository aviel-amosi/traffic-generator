#!/usr/bin/env python3
"""
iperf3 Traffic Generator - web edition.

Run this on the Jetson (any Linux with Python 3.6+ and iperf3 works, and it
also runs on Windows). Then open the page from a browser on the LAN:

    http://<this-machine-ip>:8080

Only the Python standard library is used: nothing to install besides iperf3.

    python3 iperf_web.py [--port 8080] [--iperf /usr/bin/iperf3]
"""

import argparse
import datetime
import json
import os
import re
import shlex
import shutil
import signal
import socket
import socketserver
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlparse, parse_qs

IS_WIN = os.name == "nt"
SETTINGS_FILE = os.path.join(os.path.expanduser("~"), ".iperf_web.json")
GRAPH_WINDOW = 300   # intervals kept for the graph (~5 min at -i 1)
LOG_MAX_LINES = 5000

# --------------------------------------------------------------------------
# Process runners: start iperf3, stream its output line by line, stop it
# gracefully (Ctrl+C -> iperf3 prints the final summary).
# --------------------------------------------------------------------------

ANSI_INCOMPLETE_RE = re.compile(r"\x1b(\[[0-9;?]*|\][^\x07]*)?$")
ANSI_CURSOR_POS_RE = re.compile(r"\x1b\[\d*(;\d*)?H")
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07]*\x07|\x1b[()][A-Za-z0-9]|\x1b[=>]")


class LineSplitter:
    """Turns raw terminal chunks into clean text lines."""

    def __init__(self, emit, strip_ansi):
        self.emit = emit
        self.strip_ansi = strip_ansi
        self.carry = ""
        self.partial = ""

    def feed(self, text):
        text = self.carry + text
        self.carry = ""
        if self.strip_ansi:
            m = ANSI_INCOMPLETE_RE.search(text)
            if m:
                self.carry = text[m.start():]
                text = text[:m.start()]
            text = ANSI_CURSOR_POS_RE.sub("\n", text)
            text = ANSI_RE.sub("", text)
        text = self.partial + text
        parts = text.split("\n")
        self.partial = parts.pop()
        for p in parts:
            self.emit(p.replace("\r", "").rstrip())

    def flush(self):
        rest = (self.partial + self.carry).replace("\r", "").rstrip()
        self.partial = self.carry = ""
        if self.strip_ansi:
            rest = ANSI_RE.sub("", rest)
        if rest:
            self.emit(rest)


class BaseRunner:
    live = True

    def __init__(self, on_line, on_exit):
        self.on_line = on_line
        self.on_exit = on_exit
        self.exit_code = None


class PipeRunner(BaseRunner):
    """Plain pipe. Works everywhere, but output may arrive only at the end."""

    live = False

    def start(self, argv):
        kwargs = {}
        if IS_WIN:
            kwargs["creationflags"] = 0x08000000 | 0x00000200  # NO_WINDOW | NEW_PROCESS_GROUP
        else:
            kwargs["start_new_session"] = True
        self.proc = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                     stdin=subprocess.DEVNULL, **kwargs)
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        splitter = LineSplitter(self.on_line, strip_ansi=False)
        for chunk in iter(lambda: self.proc.stdout.read1(4096) if hasattr(self.proc.stdout, "read1")
                          else self.proc.stdout.readline(), b""):
            splitter.feed(chunk.decode("utf-8", errors="replace"))
        splitter.flush()
        self.on_exit(self.proc.wait())

    def stop(self):
        try:
            if IS_WIN:
                self.proc.send_signal(signal.CTRL_BREAK_EVENT)
            else:
                os.killpg(self.proc.pid, signal.SIGINT)
        except Exception:
            self.kill()

    def kill(self):
        try:
            self.proc.kill()
        except Exception:
            pass


class PosixPtyRunner(BaseRunner):
    """Linux: run inside a pty so iperf3 line-buffers its output."""

    def start(self, argv):
        import pty
        master, slave = pty.openpty()
        self.master = master
        self.proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=slave, stderr=slave,
                                     start_new_session=True, close_fds=True)
        os.close(slave)
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        splitter = LineSplitter(self.on_line, strip_ansi=True)
        while True:
            try:
                data = os.read(self.master, 4096)
            except OSError:
                break
            if not data:
                break
            splitter.feed(data.decode("utf-8", errors="replace"))
        splitter.flush()
        try:
            os.close(self.master)
        except OSError:
            pass
        self.on_exit(self.proc.wait())

    def stop(self):
        try:
            os.killpg(self.proc.pid, signal.SIGINT)
        except Exception:
            self.kill()

    def kill(self):
        try:
            os.killpg(self.proc.pid, signal.SIGKILL)
        except Exception:
            pass


_HAS_CONPTY = False
if IS_WIN:
    import ctypes
    import ctypes.wintypes as wt

    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)

    class _COORD(ctypes.Structure):
        _fields_ = [("X", ctypes.c_short), ("Y", ctypes.c_short)]

    class _STARTUPINFOW(ctypes.Structure):
        _fields_ = [("cb", wt.DWORD), ("lpReserved", wt.LPWSTR), ("lpDesktop", wt.LPWSTR),
                    ("lpTitle", wt.LPWSTR), ("dwX", wt.DWORD), ("dwY", wt.DWORD),
                    ("dwXSize", wt.DWORD), ("dwYSize", wt.DWORD), ("dwXCountChars", wt.DWORD),
                    ("dwYCountChars", wt.DWORD), ("dwFillAttribute", wt.DWORD),
                    ("dwFlags", wt.DWORD), ("wShowWindow", wt.WORD), ("cbReserved2", wt.WORD),
                    ("lpReserved2", ctypes.c_void_p), ("hStdInput", wt.HANDLE),
                    ("hStdOutput", wt.HANDLE), ("hStdError", wt.HANDLE)]

    class _STARTUPINFOEXW(ctypes.Structure):
        _fields_ = [("StartupInfo", _STARTUPINFOW), ("lpAttributeList", ctypes.c_void_p)]

    class _PROCESS_INFORMATION(ctypes.Structure):
        _fields_ = [("hProcess", wt.HANDLE), ("hThread", wt.HANDLE),
                    ("dwProcessId", wt.DWORD), ("dwThreadId", wt.DWORD)]

    _HAS_CONPTY = hasattr(_k32, "CreatePseudoConsole")
    if _HAS_CONPTY:
        _k32.CreatePseudoConsole.argtypes = [_COORD, wt.HANDLE, wt.HANDLE, wt.DWORD,
                                             ctypes.POINTER(ctypes.c_void_p)]
        _k32.CreatePseudoConsole.restype = ctypes.c_long
        _k32.ClosePseudoConsole.argtypes = [ctypes.c_void_p]
        _k32.ClosePseudoConsole.restype = None
    _k32.CreatePipe.argtypes = [ctypes.POINTER(wt.HANDLE), ctypes.POINTER(wt.HANDLE), ctypes.c_void_p, wt.DWORD]
    _k32.InitializeProcThreadAttributeList.argtypes = [ctypes.c_void_p, wt.DWORD, wt.DWORD,
                                                       ctypes.POINTER(ctypes.c_size_t)]
    _k32.UpdateProcThreadAttribute.argtypes = [ctypes.c_void_p, wt.DWORD, ctypes.c_size_t, ctypes.c_void_p,
                                               ctypes.c_size_t, ctypes.c_void_p, ctypes.c_void_p]
    _k32.CreateProcessW.argtypes = [wt.LPCWSTR, wt.LPWSTR, ctypes.c_void_p, ctypes.c_void_p, wt.BOOL,
                                    wt.DWORD, ctypes.c_void_p, wt.LPCWSTR, ctypes.c_void_p,
                                    ctypes.POINTER(_PROCESS_INFORMATION)]
    _k32.ReadFile.argtypes = [wt.HANDLE, ctypes.c_void_p, wt.DWORD, ctypes.POINTER(wt.DWORD), ctypes.c_void_p]
    _k32.WriteFile.argtypes = [wt.HANDLE, ctypes.c_void_p, wt.DWORD, ctypes.POINTER(wt.DWORD), ctypes.c_void_p]
    _k32.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
    _k32.GetExitCodeProcess.argtypes = [wt.HANDLE, ctypes.POINTER(wt.DWORD)]
    _k32.TerminateProcess.argtypes = [wt.HANDLE, wt.UINT]
    _k32.CloseHandle.argtypes = [wt.HANDLE]

    class ConPtyRunner(BaseRunner):
        """Windows 10 1809+: run inside a pseudo console so iperf3 flushes every line."""

        def start(self, argv):
            in_r, in_w, out_r, out_w = wt.HANDLE(), wt.HANDLE(), wt.HANDLE(), wt.HANDLE()
            if not (_k32.CreatePipe(ctypes.byref(in_r), ctypes.byref(in_w), None, 0) and
                    _k32.CreatePipe(ctypes.byref(out_r), ctypes.byref(out_w), None, 0)):
                raise OSError(ctypes.get_last_error(), "CreatePipe failed")
            hpc = ctypes.c_void_p()
            hr = _k32.CreatePseudoConsole(_COORD(250, 60), in_r, out_w, 0, ctypes.byref(hpc))
            _k32.CloseHandle(in_r)
            _k32.CloseHandle(out_w)
            if hr != 0:
                _k32.CloseHandle(in_w)
                _k32.CloseHandle(out_r)
                raise OSError(hr, "CreatePseudoConsole failed")
            size = ctypes.c_size_t()
            _k32.InitializeProcThreadAttributeList(None, 1, 0, ctypes.byref(size))
            self._attr = ctypes.create_string_buffer(size.value)
            ok = (_k32.InitializeProcThreadAttributeList(self._attr, 1, 0, ctypes.byref(size)) and
                  _k32.UpdateProcThreadAttribute(self._attr, 0, 0x00020016, hpc,
                                                 ctypes.sizeof(ctypes.c_void_p), None, None))
            if not ok:
                _k32.ClosePseudoConsole(hpc)
                raise OSError(ctypes.get_last_error(), "UpdateProcThreadAttribute failed")
            si = _STARTUPINFOEXW()
            si.StartupInfo.cb = ctypes.sizeof(_STARTUPINFOEXW)
            si.StartupInfo.dwFlags = 0x00000100  # STARTF_USESTDHANDLES with NULL handles
            si.lpAttributeList = ctypes.cast(self._attr, ctypes.c_void_p)
            pi = _PROCESS_INFORMATION()
            cmdline = ctypes.create_unicode_buffer(subprocess.list2cmdline(argv))
            if not _k32.CreateProcessW(None, cmdline, None, None, False,
                                       0x00080000,  # EXTENDED_STARTUPINFO_PRESENT
                                       None, None, ctypes.byref(si), ctypes.byref(pi)):
                err = ctypes.get_last_error()
                _k32.ClosePseudoConsole(hpc)
                _k32.CloseHandle(in_w)
                _k32.CloseHandle(out_r)
                raise OSError(err, "CreateProcess failed for %s" % argv[0])
            _k32.CloseHandle(pi.hThread)
            self.hpc, self.in_w, self.out_r, self.hproc = hpc, in_w, out_r, pi.hProcess
            self._closed = False
            self._done = False
            self._lock = threading.Lock()
            threading.Thread(target=self._read, daemon=True).start()
            threading.Thread(target=self._wait, daemon=True).start()

        def _close_console(self):
            with self._lock:
                if self._closed:
                    return
                self._closed = True
            _k32.ClosePseudoConsole(self.hpc)

        def _wait(self):
            _k32.WaitForSingleObject(self.hproc, 0xFFFFFFFF)
            code = wt.DWORD()
            _k32.GetExitCodeProcess(self.hproc, ctypes.byref(code))
            self.exit_code = code.value
            time.sleep(0.3)
            self._close_console()

        def _read(self):
            splitter = LineSplitter(self.on_line, strip_ansi=True)
            buf = ctypes.create_string_buffer(8192)
            n = wt.DWORD()
            while _k32.ReadFile(self.out_r, buf, 8192, ctypes.byref(n), None) and n.value:
                splitter.feed(buf.raw[:n.value].decode("utf-8", errors="replace"))
            splitter.flush()
            self._done = True
            _k32.CloseHandle(self.out_r)
            _k32.CloseHandle(self.in_w)
            while self.exit_code is None:
                time.sleep(0.05)
            _k32.CloseHandle(self.hproc)
            self.on_exit(self.exit_code)

        def stop(self):
            if self._done:
                return
            w = wt.DWORD()
            if not _k32.WriteFile(self.in_w, b"\x03", 1, ctypes.byref(w), None):  # Ctrl+C
                self.kill()

        def kill(self):
            if self.exit_code is None and not self._done:
                _k32.TerminateProcess(self.hproc, 1)


def make_runner(on_line, on_exit):
    if IS_WIN:
        return ConPtyRunner(on_line, on_exit) if _HAS_CONPTY else PipeRunner(on_line, on_exit)
    return PosixPtyRunner(on_line, on_exit)


# --------------------------------------------------------------------------
# iperf3 output parsing
# --------------------------------------------------------------------------

INTERVAL_RE = re.compile(
    r"^\[\s*(?P<id>\d+|SUM)\]\s+(?P<start>[\d.]+)-\s*(?P<end>[\d.]+)\s+sec\s+"
    r"(?P<xfer>[\d.]+)\s+(?P<xunit>[KMGT]?Bytes)\s+(?P<bw>[\d.]+)\s+(?P<bunit>[KMGT]?bits)/sec(?P<rest>.*)$")
UDP_LOSS_RE = re.compile(r"(?P<jit>[\d.]+)\s*ms\s+(?P<lost>-?\d+)/(?P<tot>\d+)\s+\((?P<pct>[-\d.e+]+)%\)")
TCP_RETR_RE = re.compile(r"^\s*(?P<retr>\d+)\s+[\d.]+\s+[KMG]?Bytes")
BW_FACTOR = {"bits": 1e-6, "Kbits": 1e-3, "Mbits": 1.0, "Gbits": 1e3, "Tbits": 1e6}


def parse_interval(line):
    m = INTERVAL_RE.match(line)
    if not m:
        return None
    d = {
        "id": m.group("id"),
        "start": float(m.group("start")),
        "end": float(m.group("end")),
        "mbps": float(m.group("bw")) * BW_FACTOR.get(m.group("bunit"), 1.0),
        "role": None, "lost": None, "total": None, "jitter": None, "retr": None,
    }
    rest = m.group("rest")
    if "sender" in rest:
        d["role"] = "sender"
    elif "receiver" in rest:
        d["role"] = "receiver"
    lm = UDP_LOSS_RE.search(rest)
    if lm:
        d["jitter"] = float(lm.group("jit"))
        d["lost"] = max(0, int(lm.group("lost")))
        d["total"] = int(lm.group("tot"))
    rm = TCP_RETR_RE.match(rest)
    if rm:
        d["retr"] = int(rm.group("retr"))
    return d


# --------------------------------------------------------------------------
# iperf3 discovery and command building
# --------------------------------------------------------------------------

def find_iperf3():
    exe = "iperf3.exe" if IS_WIN else "iperf3"
    found = shutil.which("iperf3")
    if found:
        return found
    here = os.path.dirname(os.path.abspath(__file__))
    for base in (here, os.path.dirname(here)):
        for root, dirs, files in os.walk(base):
            if root[len(base):].count(os.sep) > 3:
                dirs[:] = []
                continue
            if exe in files:
                return os.path.join(root, exe)
    return ""


def probe_iperf3(path):
    """Return (version_string, supports_forceflush) or raise."""
    kw = {"creationflags": 0x08000000} if IS_WIN else {}
    kw.update(stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
              universal_newlines=True, timeout=5)
    out = subprocess.run([path, "--version"], **kw).stdout or ""
    version = out.splitlines()[0].strip() if out.strip() else "unknown"
    help_out = subprocess.run([path, "--help"], **kw).stdout or ""
    return version, "forceflush" in help_out


def cmd_to_str(argv):
    return subprocess.list2cmdline(argv) if IS_WIN else " ".join(shlex.quote(a) for a in argv)


DSCP_CHOICES = ["0 (BE)", "8 (CS1)", "10 (AF11)", "18 (AF21)", "26 (AF31)", "34 (AF41)",
                "40 (CS5)", "46 (EF)", "48 (CS6)", "56 (CS7)"]

# Presets based on the cases in the cheat sheets (ordered list: name, values).
PRESETS = [
    ["TCP - basic 10 s",              dict(proto="TCP", bw="", time="10", length="", mss="", window="", parallel="1")],
    ["TCP - MSS 1300",                dict(proto="TCP", bw="", time="10", length="", mss="1300", window="", parallel="1")],
    ["TCP - long test 111 s",         dict(proto="TCP", bw="", time="111", length="", mss="", window="", parallel="1")],
    ["TCP - 2 parallel streams",      dict(proto="TCP", bw="", time="10", length="", mss="", window="", parallel="2")],
    ["UDP - default 1 Mbps",          dict(proto="UDP", bw="", time="10", length="", mss="", window="", parallel="1")],
    ["UDP - 14 Mbps",                 dict(proto="UDP", bw="14M", time="10", length="", mss="", window="", parallel="1")],
    ["UDP - unlimited (-b 0)",        dict(proto="UDP", bw="0", time="10", length="", mss="", window="", parallel="1")],
    ["UDP - 14 Mbps, 1300 B pkts",    dict(proto="UDP", bw="14M", time="10", length="1300", mss="", window="", parallel="1")],
    ["UDP - 1 Mbps, 1300 B, endless", dict(proto="UDP", bw="1M", time="0", length="1300", mss="", window="", parallel="1")],
]

DEFAULTS = {
    "mode": "client", "host": "192.168.1.180", "port": "5201", "proto": "TCP", "bw": "", "time": "10",
    "length": "", "mss": "", "window": "", "parallel": "1", "interval": "1", "dscp": "0 (BE)",
    "reverse": False, "server_output": False, "one_off": False,
}
BOOL_KEYS = ("reverse", "server_output", "one_off")

HOST_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.\-:]*$")


def clean_params(raw):
    p = dict(DEFAULTS)
    if isinstance(raw, dict):
        for k in DEFAULTS:
            if k in raw:
                if k in BOOL_KEYS:
                    p[k] = bool(raw[k])
                else:
                    p[k] = str(raw[k]).strip()[:64]
    if p["mode"] not in ("client", "server"):
        p["mode"] = "client"
    if p["proto"] not in ("TCP", "UDP"):
        p["proto"] = "TCP"
    return p


def build_argv(p, iperf, forceflush):
    """Return (argv, errors) for the given clean params."""
    errors = []
    argv = [iperf or "iperf3"]

    def num(key, label, allow_suffix=False, minimum=0):
        val = p[key]
        if not val:
            return None
        pat = r"^\d+(\.\d+)?[KMGkmg]?$" if allow_suffix else r"^\d+$"
        if not re.match(pat, val) or (not allow_suffix and int(val) < minimum):
            errors.append("%s: '%s' is not valid" % (label, val))
            return None
        return val

    port = num("port", "Port", minimum=1)
    if port and int(port) > 65535:
        errors.append("Port: '%s' is not valid" % port)
        port = None
    interval = p["interval"] if re.match(r"^\d+(\.\d+)?$", p["interval"] or "") else None
    if p["interval"] and interval is None:
        errors.append("Report interval: '%s' is not valid" % p["interval"])

    if p["mode"] == "server":
        argv.append("-s")
        if p["one_off"]:
            argv.append("-1")
    else:
        host = p["host"]
        if not host:
            errors.append("Server IP is required")
        elif not HOST_RE.match(host):
            errors.append("Server IP: '%s' is not valid" % host)
            host = ""
        argv += ["-c", host or "<server-ip>"]
        if p["proto"] == "UDP":
            argv.append("-u")
        bw = num("bw", "Bandwidth", allow_suffix=True)
        if bw is not None:
            argv += ["-b", bw]
        t = num("time", "Duration")
        if t is not None:
            argv += ["-t", t]
        ln = num("length", "Packet length", allow_suffix=True)
        if ln is not None:
            argv += ["-l", ln]
        if p["proto"] == "TCP":
            mss = num("mss", "TCP MSS", minimum=1)
            if mss is not None:
                argv += ["-M", mss]
            w = num("window", "TCP window", allow_suffix=True)
            if w is not None:
                argv += ["-w", w]
        par = num("parallel", "Streams", minimum=1)
        if par is not None and par != "1":
            argv += ["-P", par]
        dscp_txt = p["dscp"].split(" ")[0] if p["dscp"] else ""
        if dscp_txt:
            if re.match(r"^\d+$", dscp_txt) and 0 <= int(dscp_txt) <= 63:
                if int(dscp_txt):
                    argv += ["-S", str(int(dscp_txt) << 2)]
            else:
                errors.append("DSCP: '%s' must be 0-63" % dscp_txt)
        if p["reverse"]:
            argv.append("-R")
        if p["server_output"]:
            argv.append("--get-server-output")
    if port and port != "5201":
        argv += ["-p", port]
    if interval and interval != "1":
        argv += ["-i", interval]
    argv += ["-f", "m"]
    if forceflush:
        argv.append("--forceflush")
    return argv, errors


def load_settings():
    try:
        with open(SETTINGS_FILE, "r") as f:
            return clean_params(json.load(f))
    except Exception:
        return dict(DEFAULTS)


def save_settings(p):
    try:
        with open(SETTINGS_FILE, "w") as f:
            json.dump(p, f, indent=1)
    except Exception:
        pass


def app_version():
    """Version of this tool: the deploy marker on the Jetson, else the repo's VERSION file."""
    here = os.path.dirname(os.path.abspath(__file__))
    info = {}
    try:
        with open(os.path.join(here, ".deployed_version"), "r") as f:
            for line in f:
                k, _, v = line.strip().partition("=")
                if k in ("version", "commit", "changes") and v:
                    info[k] = v
    except Exception:
        pass
    if info.get("version"):
        return {"version": info["version"], "commit": info.get("commit", ""),
                "changes": info.get("changes", ""), "dev": False}
    try:
        with open(os.path.join(here, "..", "..", "VERSION"), "r") as f:
            v = f.readline().strip()
        if v:
            return {"version": v, "commit": "", "changes": "", "dev": True}
    except Exception:
        pass
    return {"version": "unknown", "commit": "", "changes": "", "dev": False}


def local_ips():
    ips = []
    if not IS_WIN:
        try:
            out = subprocess.run(["ip", "-4", "-o", "addr", "show"], stdout=subprocess.PIPE,
                                 stderr=subprocess.DEVNULL, universal_newlines=True, timeout=3).stdout
            for m in re.finditer(r"^\d+:\s+(\S+)\s+inet\s+([\d.]+)/", out, re.M):
                if not m.group(2).startswith("127."):
                    ips.append([m.group(1), m.group(2)])
        except Exception:
            pass
    if not ips:
        try:
            for ip in socket.gethostbyname_ex(socket.gethostname())[2]:
                if not ip.startswith("127."):
                    ips.append(["", ip])
        except Exception:
            pass
    return ips


# --------------------------------------------------------------------------
# Test session: one iperf3 process at a time, shared by every open browser
# --------------------------------------------------------------------------

class Session:
    def __init__(self, iperf, version, forceflush):
        self.lock = threading.RLock()
        self.iperf = iperf
        self.version = version
        self.forceflush = forceflush
        self.runner = None
        self.stopping = False
        self.run_id = 0
        self.epoch = "%x" % int(time.time() * 1000)
        self.lines = []      # (seq, text, tag)
        self.seq = 0
        self.params = load_settings()
        self.run_params = dict(self.params)
        self.cmd = ""
        self.reset_stats()

    # ---- log ----
    def log(self, text, tag=None):
        with self.lock:
            self.seq += 1
            self.lines.append((self.seq, text, tag))
            if len(self.lines) > LOG_MAX_LINES:
                del self.lines[:len(self.lines) - LOG_MAX_LINES]

    # ---- run control ----
    def preview(self, raw):
        p = clean_params(raw)
        argv, errors = build_argv(p, self.iperf, self.forceflush)
        return {"cmd": cmd_to_str([os.path.basename(argv[0])] + argv[1:]), "errors": errors}

    def set_params(self, raw):
        """Changes some of the saved page settings (e.g. the Server IP for the current network
        profile, from start_server.bat); the other settings are kept. A page opened afterwards
        shows them. A running test is not affected."""
        with self.lock:
            merged = dict(self.params)
            if isinstance(raw, dict):
                merged.update({k: v for k, v in raw.items() if k in DEFAULTS})
            self.params = clean_params(merged)
            save_settings(self.params)
            return dict(self.params)

    def start(self, raw):
        with self.lock:
            if self.runner:
                return ["A test is already running - press Stop first"]
            p = clean_params(raw)
            argv, errors = build_argv(p, self.iperf, self.forceflush)
            if not self.iperf or not os.path.isfile(self.iperf):
                errors.insert(0, "iperf3 was not found on this machine (sudo apt install iperf3)")
            if errors:
                return errors
            self.params = p
            self.run_params = dict(p)
            save_settings(p)
            self.reset_stats()
            self.run_id += 1
            run_id = self.run_id
            self.cmd = cmd_to_str(argv)
            self.log("")
            self.log("=== %s  %s" % (datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), self.cmd), "info")

            def on_line(line):
                self.on_line(run_id, line)

            def on_exit(code):
                self.on_exit(run_id, code)

            runner = make_runner(on_line, on_exit)
            try:
                runner.start(argv)
            except Exception as ex:  # noqa: BLE001
                if IS_WIN and not isinstance(runner, PipeRunner):
                    self.log("(pseudo console unavailable: %s; output may appear only at the end)" % ex, "warn")
                    runner = PipeRunner(on_line, on_exit)
                    try:
                        runner.start(argv)
                    except Exception as ex2:  # noqa: BLE001
                        self.log("Failed to start iperf3: %s" % ex2, "err")
                        return ["Failed to start iperf3: %s" % ex2]
                else:
                    self.log("Failed to start iperf3: %s" % ex, "err")
                    return ["Failed to start iperf3: %s" % ex]
            self.runner = runner
            self.stopping = False
            return []

    def stop(self):
        with self.lock:
            runner = self.runner
            if not runner:
                return
            self.stopping = True
        runner.stop()

        def kill_if_stuck():
            with self.lock:
                stuck = self.runner is runner
            if stuck:  # e.g. a server waiting for a client ignores Ctrl+C
                runner.kill()

        t = threading.Timer(2.5, kill_if_stuck)
        t.daemon = True
        t.start()

    def kill(self):
        with self.lock:
            runner = self.runner
        if runner:
            runner.kill()

    def on_exit(self, run_id, code):
        with self.lock:
            if run_id != self.run_id:
                return
            self.log("=== iperf3 exited (code %s)" % code, "info")
            self.runner = None
            self.stopping = False

    # ---- parsing / stats (same logic as the desktop GUI) ----
    def reset_stats(self):
        self.agg = {}
        self.summaries = []
        self.retr_total = 0
        self.retr_seen = False   # iperf3 prints a Retr column only on the TCP sender (not with -R)
        self.server_section = False

    def merge_server_interval(self, d):
        """Add the receiver's loss/jitter (from --get-server-output) to the client's points."""
        if d["lost"] is None or not self.agg:
            return
        key = min(self.agg, key=lambda k: abs(k - d["end"]))
        if abs(key - d["end"]) > 0.5 * self.interval_len():
            return
        a = self.agg[key]
        if not a.get("srv"):  # first server line for this point replaces client-side values
            a["srv"] = True
            a["lost"], a["total"], a["jit"] = 0, 0, []
        a["has_loss"] = True
        if d["id"] == "SUM":
            if not a.get("srv_streams"):
                a["lost"], a["total"] = d["lost"], d["total"]
        else:
            a["srv_streams"] = True
            a["lost"] += d["lost"]
            a["total"] += d["total"]
            if d["jitter"] is not None:
                a["jit"].append(d["jitter"])

    def interval_len(self):
        try:
            return float(self.run_params.get("interval") or 1)
        except ValueError:
            return 1.0

    def on_line(self, run_id, line):
        with self.lock:
            if run_id != self.run_id or not line.strip():
                return
            tag = None
            low = line.lower()
            if "error" in low or "unable" in low:
                tag = "err"
            elif "out of order" in low or "interrupt" in low:
                tag = "warn"
            elif "accepted connection" in low:
                tag = "info"
            d = parse_interval(line)
            if d and (d["role"] or (d["start"] == 0 and d["end"] - d["start"] > self.interval_len() * 1.5)):
                tag = "sum"
            self.log(line, tag)

            client = self.run_params.get("mode") == "client"
            if client and line.strip() == "Server output:":
                # --get-server-output: the server's report follows (same test, other side)
                self.server_section = True
                return
            if "accepted connection" in low:
                if not client:  # new test on the server: start a fresh graph
                    self.reset_stats()
                return
            if not d:
                return
            if tag == "sum":
                self.summaries.append(d)
                return
            if d["end"] - d["start"] < 0.1 * self.interval_len():
                return  # zero-length tail interval (e.g. 4.00-4.00) - would spike the graph
            if self.server_section:
                self.merge_server_interval(d)
                return
            key = round(d["end"], 2)
            a = self.agg.setdefault(key, {"start": d["start"], "end": d["end"], "sum": 0.0, "sum_line": None,
                                          "lost": 0, "total": 0, "jit": [], "has_loss": False, "retr": None})
            if d["id"] == "SUM":
                a["sum_line"] = d["mbps"]
            else:
                a["sum"] += d["mbps"]
                if d["jitter"] is not None:
                    a["jit"].append(d["jitter"])
            if d["lost"] is not None and d["id"] != "SUM":
                a["has_loss"] = True
                a["lost"] += d["lost"]
                a["total"] += d["total"]
            elif d["lost"] is not None and d["id"] == "SUM" and not a["has_loss"]:
                a["has_loss"] = True
                a["lost"], a["total"] = d["lost"], d["total"]
            if d["retr"] is not None and d["id"] != "SUM":
                self.retr_total += d["retr"]
                self.retr_seen = True
                a["retr"] = (a["retr"] or 0) + d["retr"]
            if len(self.agg) > GRAPH_WINDOW * 2:
                for k in sorted(self.agg)[:len(self.agg) - GRAPH_WINDOW]:
                    del self.agg[k]

    def series(self):
        out = []
        for k in sorted(self.agg):
            a = self.agg[k]
            bw = a["sum_line"] if a["sum_line"] is not None else a["sum"]
            if a["has_loss"]:
                loss = (100.0 * a["lost"] / a["total"]) if a["total"] else 0.0
            else:
                loss = None
            jit = sum(a["jit"]) / len(a["jit"]) if a["jit"] else None
            out.append([a["start"], a["end"], round(bw, 4), loss, jit, a["lost"], a["total"], a.get("retr")])
        return out

    @staticmethod
    def weighted_avg(s):
        dur = sum(max(p[1] - p[0], 0) for p in s)
        if dur <= 0:
            return sum(p[2] for p in s) / len(s)
        return sum(p[2] * max(p[1] - p[0], 0) for p in s) / dur

    def stats(self, s):
        dash = "—"
        out = {"now": dash, "avg": dash, "min": dash, "max": dash, "loss": dash, "jitter": dash, "retr": dash}
        if not s:
            return out
        bws = [p[2] for p in s]
        out["now"] = "%.2f Mbps" % bws[-1]
        out["avg"] = "%.2f Mbps" % self.weighted_avg(s)
        out["min"] = "%.2f Mbps" % min(bws)
        out["max"] = "%.2f Mbps" % max(bws)
        lossy = [p for p in s if p[3] is not None]
        if lossy:
            lost = sum(p[5] for p in lossy)
            total = sum(p[6] for p in lossy)
            out["loss"] = "%.2f%%  (%d/%d)" % ((100.0 * lost / total) if total else 0, lost, total)
        jit = [p[4] for p in s if p[4] is not None]
        if jit:
            out["jitter"] = "%.3f ms" % jit[-1]
        if not lossy:
            # UDP sender: loss is known only from the receiver's final report.
            lossd = self.summary_loss()
            if lossd:
                lost, total = lossd["lost"], lossd["total"]
                out["loss"] = "%.2f%%  (%d/%d)" % ((100.0 * lost / total) if total else 0, lost, total)
                out["jitter"] = "%.3f ms" % lossd["jitter"]
        if self.retr_seen and self.run_params.get("mode") == "client":
            out["retr"] = str(self.retr_total)
        return out

    def summary_sums(self):
        return [d for d in self.summaries if d["id"] == "SUM"] or self.summaries

    def summary_loss(self):
        return next((d for d in reversed(self.summary_sums()) if d["lost"] is not None), None)

    def final(self, s):
        if not self.summaries:
            return ""
        sums = self.summary_sums()
        sender = next((d for d in sums if d["role"] == "sender"), None)
        receiver = next((d for d in sums if d["role"] == "receiver"), None)
        parts = []
        # iperf3 3.1.3 prints 0.00 for the side it has no data for, so zeros are skipped.
        if sender and sender["mbps"] > 0:
            parts.append("Sender: %.2f Mbps" % sender["mbps"])
        if receiver and receiver["mbps"] > 0:
            parts.append("Receiver: %.2f Mbps" % receiver["mbps"])
        if not parts:
            best = max(sums, key=lambda d: d["mbps"])
            if best["mbps"] > 0:
                parts.append("Result: %.2f Mbps" % best["mbps"])
            elif s:
                parts.append("Average: %.2f Mbps" % self.weighted_avg(s))
        lossd = self.summary_loss()
        if lossd:
            pct = 100.0 * lossd["lost"] / lossd["total"] if lossd["total"] else 0
            parts.append("Loss: %d/%d (%.2f%%)" % (lossd["lost"], lossd["total"], pct))
            parts.append("Jitter: %.3f ms" % lossd["jitter"])
        return "   ·   ".join(parts)

    def snapshot(self, since, epoch):
        with self.lock:
            if epoch != self.epoch:
                since = 0
            if self.lines:
                first = self.lines[0][0]
                lines = self.lines[max(0, since - first + 1):]
            else:
                lines = []
            if self.runner:
                if self.stopping:
                    status = "stopping"
                elif self.run_params.get("mode") == "server":
                    status = "listening"
                else:
                    status = "running"
            else:
                status = "idle"
            s = self.series()
            return {
                "epoch": self.epoch, "run_id": self.run_id, "status": status,
                "cmd": self.cmd, "run_params": self.run_params,
                "lines": lines, "next": self.seq,
                "series": s[-GRAPH_WINDOW:], "stats": self.stats(s), "final": self.final(s),
            }


# --------------------------------------------------------------------------
# HTTP server
# --------------------------------------------------------------------------

class ThreadingServer(socketserver.ThreadingMixIn, HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


class Handler(BaseHTTPRequestHandler):
    server_version = "iperf-web/" + app_version()["version"]

    def log_message(self, fmt, *args):  # keep the terminal quiet
        pass

    def send_body(self, body, ctype, code=200):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def send_json(self, obj, code=200):
        self.send_body(json.dumps(obj).encode("utf-8"), "application/json; charset=utf-8", code)

    def do_GET(self):
        session = self.server.session
        u = urlparse(self.path)
        if u.path in ("/", "/index.html"):
            self.send_body(PAGE.encode("utf-8"), "text/html; charset=utf-8")
        elif u.path == "/api/info":
            self.send_json({
                "version": session.version, "iperf": session.iperf, "forceflush": session.forceflush,
                "hostname": socket.gethostname(), "ips": local_ips(), "web_port": self.server.server_port,
                "platform": "Windows" if IS_WIN else "Linux",
                "live": IS_WIN and _HAS_CONPTY or not IS_WIN,
                "presets": PRESETS, "dscp": DSCP_CHOICES, "params": session.params,
                "app_version": app_version(),
            })
        elif u.path == "/api/state":
            q = parse_qs(u.query)
            try:
                since = int(q.get("since", ["0"])[0] or 0)
            except ValueError:
                since = 0
            self.send_json(session.snapshot(since, q.get("epoch", [""])[0]))
        else:
            self.send_body(b"Not found", "text/plain", 404)

    def do_POST(self):
        session = self.server.session
        # JSON only: a foreign web page cannot send this without a CORS preflight.
        if not self.headers.get("Content-Type", "").startswith("application/json"):
            self.send_json({"errors": ["Content-Type must be application/json"]}, 415)
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
            data = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
        except Exception:
            self.send_json({"errors": ["Bad request"]}, 400)
            return
        path = urlparse(self.path).path
        if path == "/api/preview":
            self.send_json(session.preview(data))
        elif path == "/api/start":
            errors = session.start(data)
            self.send_json({"ok": not errors, "errors": errors})
        elif path == "/api/stop":
            session.stop()
            self.send_json({"ok": True})
        elif path == "/api/params":
            self.send_json({"ok": True, "params": session.set_params(data)})
        else:
            self.send_json({"errors": ["Not found"]}, 404)


def main():
    ap = argparse.ArgumentParser(description="iperf3 traffic generator - web UI")
    ap.add_argument("--port", type=int, default=8080, help="web page port (default 8080)")
    ap.add_argument("--bind", default="0.0.0.0", help="address to listen on (default: all)")
    ap.add_argument("--iperf", default="", help="path to the iperf3 binary (default: auto)")
    args = ap.parse_args()

    iperf = args.iperf or find_iperf3()
    version, forceflush = "iperf3 not found", False
    if iperf:
        try:
            version, forceflush = probe_iperf3(iperf)
        except Exception as ex:  # noqa: BLE001
            version = "iperf3 error: %s" % ex
    session = Session(iperf, version, forceflush)

    try:
        server = ThreadingServer((args.bind, args.port), Handler)
    except OSError as ex:
        print("Cannot listen on port %d: %s" % (args.port, ex))
        print("Is it already running? Try another port: python3 iperf_web.py --port 8081")
        sys.exit(1)
    server.session = session

    print("iperf3 web UI is running.")
    print("  iperf3 : %s (%s)" % (iperf or "-", version))
    print("  Open in a browser on the other computer:")
    for name, ip in local_ips():
        print("    http://%s:%d   %s" % (ip, args.port, name))
    print("  On this machine: http://localhost:%d" % args.port)
    print("Press Ctrl+C to stop.")
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        session.kill()
        server.server_close()


# --------------------------------------------------------------------------
# The page (HTML + CSS + JS, no external files - works without internet)
# --------------------------------------------------------------------------

PAGE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>iperf3 Traffic Generator</title>
<script>
(function () {
  var root = document.documentElement, q = location.search;
  // Inside the Traffic Generator app: ?theme=app or ?theme=app-light, and ?lang=he. The Jetson's own screen has neither.
  var m = /[?&]theme=(app-light|app)(&|$)/.exec(q);
  if (m) { root.dataset.theme = m[1]; root.dataset.app = "1"; }
  else {
    try { var t = localStorage.getItem("iperf_web.theme"); if (t === "light" || t === "dark") root.dataset.theme = t; } catch (e) {}
  }
  if (/[?&]lang=he(&|$)/.test(q)) { root.lang = "he"; root.dir = "rtl"; }
})();
</script>
<style>
:root{
  --bg:#f3f4f6; --panel:#ffffff; --ink:#18202e; --muted:#6b7280; --line:#e2e5ea; --field:#f8f9fb;
  --accent:#2160d8; --accent-ink:#ffffff; --accent-soft:#e7eefc;
  --good:#0f7b54; --good-soft:#e3f4ec; --bad:#c23a32; --bad-soft:#fbe9e7; --warn:#a35f00; --warn-soft:#fdf1dc;
  --chart-bw:#2160d8; --chart-fill:rgba(33,96,216,.10); --chart-loss:#d0453c; --grid:#eceef2; --axis:#8a919c;
  --chart-jitter:#7c4dd6; --chart-lost:#c2410c; --chart-retr:#b7791f;
  --log-bg:#111722; --log-ink:#d3d9e3; --log-info:#7fb0ff; --log-sum:#7ee0a8; --log-warn:#f2c26b; --log-err:#ff8a80;
  color-scheme:light;
}
@media (prefers-color-scheme: dark){
  :root:not([data-theme="light"]){
    --bg:#0f131a; --panel:#171c25; --ink:#e6e9ef; --muted:#9099a8; --line:#283040; --field:#1d2330;
    --accent:#5b8cff; --accent-ink:#0b1020; --accent-soft:#1e2a45;
    --good:#4cc38a; --good-soft:#15302a; --bad:#ff7b72; --bad-soft:#3a1d1c; --warn:#f0b452; --warn-soft:#3a2c14;
    --chart-bw:#6f9bff; --chart-fill:rgba(111,155,255,.13); --chart-loss:#ff7b72; --grid:#232a37; --axis:#7d8696;
    --chart-jitter:#b49bff; --chart-lost:#ff9e6b; --chart-retr:#f0c05a;
    --log-bg:#0b0f15;
    color-scheme:dark;
  }
}
:root[data-theme="dark"]{
  --bg:#0f131a; --panel:#171c25; --ink:#e6e9ef; --muted:#9099a8; --line:#283040; --field:#1d2330;
  --accent:#5b8cff; --accent-ink:#0b1020; --accent-soft:#1e2a45;
  --good:#4cc38a; --good-soft:#15302a; --bad:#ff7b72; --bad-soft:#3a1d1c; --warn:#f0b452; --warn-soft:#3a2c14;
  --chart-bw:#6f9bff; --chart-fill:rgba(111,155,255,.13); --chart-loss:#ff7b72; --grid:#232a37; --axis:#7d8696;
  --chart-jitter:#b49bff; --chart-lost:#ff9e6b; --chart-retr:#f0c05a;
  --log-bg:#0b0f15;
  color-scheme:dark;
}
*{box-sizing:border-box}
html,body{margin:0;background:var(--bg);color:var(--ink);
  font:14px/1.4 "Segoe UI",system-ui,-apple-system,Roboto,Ubuntu,sans-serif}
header{display:flex;align-items:center;gap:14px;flex-wrap:wrap;padding:12px 20px;
  background:var(--panel);border-bottom:1px solid var(--line)}
header h1{font-size:17px;margin:0;font-weight:650;letter-spacing:.2px}
header .meta{color:var(--muted);font-size:12.5px}
.ver{font-size:11.5px;font-weight:650;padding:2px 8px;border-radius:999px;background:var(--accent-soft);color:var(--accent);
  font-variant-numeric:tabular-nums;cursor:default}
.ver:empty{display:none}
#theme{padding:4px 10px;font-size:15px;line-height:1.2;min-width:38px}
header .spacer{flex:1}
.pill{display:inline-flex;align-items:center;gap:7px;padding:4px 11px;border-radius:999px;font-size:12.5px;
  font-weight:600;background:var(--field);color:var(--muted);border:1px solid var(--line)}
.pill::before{content:"";width:8px;height:8px;border-radius:50%;background:currentColor}
.pill.running,.pill.listening{background:var(--good-soft);color:var(--good);border-color:transparent}
.pill.running::before,.pill.listening::before{animation:pulse 1.2s infinite}
.pill.stopping{background:var(--warn-soft);color:var(--warn);border-color:transparent}
.pill.offline{background:var(--bad-soft);color:var(--bad);border-color:transparent}
@keyframes pulse{50%{opacity:.35}}
.layout{display:grid;grid-template-columns:350px minmax(0,1fr);gap:16px;padding:16px 20px;max-width:1600px;margin:0 auto}
.card{background:var(--panel);border:1px solid var(--line);border-radius:10px}
aside.card{padding:16px;align-self:start}
fieldset{border:0;margin:0;padding:0;min-width:0}
.sec{font-size:11px;font-weight:700;letter-spacing:.7px;text-transform:uppercase;color:var(--muted);margin:16px 0 8px}
.sec:first-child{margin-top:0}
.seg{display:flex;background:var(--field);border:1px solid var(--line);border-radius:8px;padding:3px;gap:3px}
.seg label{flex:1;display:flex;flex-direction:column;align-items:center;gap:1px;text-align:center;padding:7px 4px;
  border-radius:6px;cursor:pointer;font-weight:650;color:var(--muted);user-select:none;transition:background .12s,color .12s}
.seg label small{font-size:11px;font-weight:500;line-height:1.25;opacity:.85}
.seg label:hover{color:var(--ink)}
.seg input{position:absolute;width:0;height:0;margin:0;opacity:0 !important;pointer-events:none}
/* input comes right before its label: "input:checked + label" works in old browsers too
   (the Jetson has Chromium 85: no parent selector there, see tests/test_e2e.py) */
.seg input:checked + label{background:var(--accent);color:var(--accent-ink);box-shadow:0 1px 3px rgba(0,0,0,.18)}
.seg input:focus + label{box-shadow:0 0 0 3px var(--accent-soft)}
.seg input:checked:focus + label{box-shadow:0 0 0 3px var(--accent-soft),0 1px 3px rgba(0,0,0,.18)}
.seg.choice label{font-size:14.5px}
.seg.mini{padding:2px;gap:2px}
.seg.mini label{padding:3px 11px;font-size:12.5px}
.seg.off{opacity:.45}
.seg.off label{cursor:default}
.hint{font-size:12px;color:var(--muted);margin-top:6px;min-height:16px}
.grid2{display:grid;grid-template-columns:1fr 1fr;gap:8px 10px}
.fld{display:flex;flex-direction:column;gap:3px;min-width:0}
.fld span{font-size:12px;color:var(--muted)}
.fld.full{grid-column:1/-1}
input[type=text],select{width:100%;padding:7px 9px;border:1px solid var(--line);border-radius:7px;background:var(--field);
  color:var(--ink);font:inherit;outline:none}
input[type=text]:focus,select:focus{border-color:var(--accent);box-shadow:0 0 0 3px var(--accent-soft)}
input:disabled,select:disabled{opacity:.45}
.fld.off{opacity:.45}
.checks{display:flex;flex-direction:column;gap:7px;margin-top:4px}
.checks label{display:flex;align-items:flex-start;gap:8px;cursor:pointer}
.checks input{margin-top:3px;accent-color:var(--accent)}
.checks small{color:var(--muted)}
.checks label.off{opacity:.45;cursor:default}
.cmd{display:flex;gap:6px;align-items:stretch}
.cmd code{flex:1;min-width:0;font:12px/1.45 Consolas,"DejaVu Sans Mono",monospace;background:var(--field);
  border:1px solid var(--line);border-radius:7px;padding:7px 9px;word-break:break-all}
.errors{color:var(--bad);font-size:12.5px;margin-top:6px}
.errors:empty{display:none}
.actions{display:flex;gap:10px;margin-top:16px}
button{font:inherit;font-weight:600;border-radius:8px;border:1px solid var(--line);background:var(--field);color:var(--ink);
  padding:7px 12px;cursor:pointer}
button:hover:not(:disabled){border-color:var(--accent)}
button:disabled{opacity:.45;cursor:default}
button.big{flex:1;padding:11px 0;font-size:15px}
button.primary{background:var(--accent);color:var(--accent-ink);border-color:transparent}
button.danger{background:var(--bad);color:#fff;border-color:transparent}
.about{margin-top:16px;padding-top:12px;border-top:1px solid var(--line);font-size:12px;color:var(--muted)}
.about b{color:var(--ink);font-weight:600}
main{display:flex;flex-direction:column;gap:16px;min-width:0}
.stats{display:grid;grid-template-columns:repeat(7,minmax(0,1fr));gap:10px}
.stat{padding:10px 12px}
.stat .k{font-size:11.5px;color:var(--muted)}
.stat .v{font-size:18px;font-weight:650;margin-top:2px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;
  font-variant-numeric:tabular-nums}
.chartbar{display:flex;align-items:center;gap:10px;flex-wrap:wrap}
.chartbar b{font-size:13.5px}
.chartbar .lbl{font-size:12.5px;color:var(--muted)}
.chartbar .spacer{flex:1}
.chartbar select{width:auto;padding:5px 8px}
.charts{display:grid;grid-template-columns:repeat(var(--cols,1),minmax(0,1fr));gap:12px}
.charts-empty{padding:28px;text-align:center;color:var(--muted);border-style:dashed}
.charts-empty[hidden]{display:none}
.chart{padding:10px 14px 8px;min-width:0}
.chart-head{display:flex;align-items:center;gap:12px;font-size:12.5px;color:var(--muted);margin-bottom:6px;flex-wrap:wrap}
.chart-head select{width:auto;padding:4px 7px;font-weight:650;color:var(--ink)}
.chart-head .spacer{flex:1}
.chart-head .del{padding:2px 9px;font-size:13px;color:var(--muted)}
.chart-head .del:hover{color:var(--bad);border-color:var(--bad)}
.key{display:inline-flex;align-items:center;gap:6px}
.key i{display:inline-block;width:16px;height:0;border-top:2.5px solid var(--kc,var(--chart-bw))}
.key.loss i{border-top:2px dashed var(--chart-loss)}
.key[hidden]{display:none}
.canvas-wrap{position:relative;height:330px}
.charts.multi .canvas-wrap{height:240px}
canvas{position:absolute;top:0;left:0;width:100%;height:100%}
.final{padding:10px 14px;font-weight:600;font-variant-numeric:tabular-nums}
.final:empty{display:none}
.final::before{content:"Final  ";color:var(--muted);font-weight:500}
.logcard{display:flex;flex-direction:column;min-height:0}
.logbar{display:flex;align-items:center;gap:8px;padding:8px 10px;border-bottom:1px solid var(--line)}
.logbar b{font-size:13.5px;margin-right:auto}
.logbar label{font-size:12.5px;color:var(--muted);display:flex;gap:5px;align-items:center}
#log{background:var(--log-bg);color:var(--log-ink);font:12px/1.5 Consolas,"DejaVu Sans Mono",monospace;
  height:300px;overflow:auto;padding:8px 12px;border-radius:0 0 10px 10px;white-space:pre}
#log .info{color:var(--log-info)} #log .sum{color:var(--log-sum);font-weight:700}
#log .warn{color:var(--log-warn)} #log .err{color:var(--log-err)}
@media (max-width:1250px){.stats{grid-template-columns:repeat(4,minmax(0,1fr))}}
@media (max-width:900px){
  .layout{grid-template-columns:minmax(0,1fr);padding:12px 16px}
  header{padding:10px 16px}
  .stats{grid-template-columns:repeat(2,minmax(0,1fr))}
  .charts{grid-template-columns:minmax(0,1fr)}
  .canvas-wrap,.charts.multi .canvas-wrap{height:240px}
  #colsctl,#colslbl{display:none}
}
/* ---- inside the Traffic Generator app (?theme=app / app-light): its colors, compact, charts fill the height, touch sizes */
:root[data-theme="app"]{
  --bg:#121316; --panel:#1a1b1f; --ink:#ece6da; --muted:#a39d90; --line:rgba(201,164,92,.16); --field:#15161a;
  --accent:#c9a45c; --accent-ink:#121316; --accent-soft:rgba(201,164,92,.18);
  --good:#6cc79a; --good-soft:rgba(108,199,154,.14); --bad:#e2675f; --bad-soft:rgba(226,103,95,.14); --warn:#e3b341; --warn-soft:rgba(227,179,65,.14);
  --chart-bw:#c9a45c; --chart-fill:rgba(201,164,92,.13); --chart-loss:#e2675f; --grid:rgba(255,255,255,.06); --axis:#8a8478;
  --chart-jitter:#b49bff; --chart-lost:#e8915c; --chart-retr:#6fb6d8;
  --log-bg:#0e0f12; --log-ink:#d8d2c4; --log-info:#8fb7e8; --log-sum:#6cc79a; --log-warn:#e3b341; --log-err:#e2675f;
  color-scheme:dark;
}
:root[data-theme="app-light"]{
  --bg:#f4f1ea; --panel:#ffffff; --ink:#24211c; --muted:#7a7266; --line:rgba(150,115,50,.22); --field:#f8f6f1;
  --accent:#a8823c; --accent-ink:#ffffff; --accent-soft:rgba(168,130,60,.16);
  --good:#2f9466; --good-soft:rgba(47,148,102,.12); --bad:#c4473f; --bad-soft:rgba(196,71,63,.10); --warn:#9a6a00; --warn-soft:rgba(154,106,0,.10);
  --chart-bw:#a8823c; --chart-fill:rgba(168,130,60,.12); --chart-loss:#c4473f; --grid:rgba(0,0,0,.07); --axis:#8a8276;
  --chart-jitter:#6d4fc4; --chart-lost:#c2611f; --chart-retr:#2f78a8;
  --log-bg:#faf8f3; --log-ink:#3a352c; --log-info:#2f6db3; --log-sum:#2f9466; --log-warn:#9a6a00; --log-err:#c4473f;
  color-scheme:light;
}
.app-only{display:none}
[data-app] .app-only{display:inline-flex}
[data-app] body{display:flex;flex-direction:column;height:100vh;overflow:hidden;font-size:13px;touch-action:manipulation}
[data-app] header{padding:6px 12px;gap:10px}
[data-app] header h1,[data-app] .ver,[data-app] #theme{display:none}
[data-app] .layout{flex:1;min-height:0;max-width:none;width:100%;grid-template-columns:280px minmax(0,1fr);gap:10px;padding:10px}
[data-app] aside.card{overflow:auto;max-height:100%;padding:12px;-webkit-overflow-scrolling:touch}
[data-app] main{min-height:0;overflow:auto;gap:10px}
[data-app] .card{border-radius:12px}
[data-app] .sec{font-family:Bahnschrift,"Segoe UI",sans-serif;letter-spacing:.12em;color:var(--accent);margin:14px 0 6px}
[data-app] .sec:first-child{margin-top:0}
[data-app] input[type=text],[data-app] select{min-height:44px;padding:8px 10px}
[data-app] .seg label{min-height:44px;justify-content:center}
[data-app] .seg.mini label{min-height:36px}
[data-app] button{min-height:44px;padding:8px 14px}
[data-app] .chart-head select,[data-app] .chartbar select{min-height:40px}
[data-app] .chart-head .del{min-height:40px;min-width:40px}
[data-app] .checks label{min-height:40px;align-items:center}
[data-app] .checks input{width:20px;height:20px;margin-top:0;flex:none}
[data-app] .cmd code{font-family:"Cascadia Mono",Consolas,monospace}
[data-app] button.primary{background:var(--accent);color:var(--accent-ink)}
[data-app] button.danger{background:transparent;color:var(--bad);border-color:var(--bad)}
[data-app] button.big{padding:12px 0;font-size:15px;letter-spacing:.04em}
[data-app] .adv{display:none}
[data-app].showadv .adv{display:flex}
[data-app].showadv .grid2 .adv{display:flex}
[data-app] .about{display:none}
[data-app] .stats{grid-template-columns:repeat(7,minmax(0,1fr));gap:6px}
[data-app] .stat{padding:7px 10px}
[data-app] .stat .v{font-family:Bahnschrift,"Segoe UI",sans-serif;font-size:16px;font-weight:600}
[data-app] .charts{flex:1 1 0;min-height:300px;grid-auto-rows:minmax(200px,1fr)}
[data-app] .chart{display:flex;flex-direction:column}
[data-app] .charts .canvas-wrap{flex:1;height:auto;min-height:160px}
[data-app] .logcard.folded #log{display:none}
[data-app] #log{height:220px}
@media (max-width:1050px){[data-app] .stats{grid-template-columns:repeat(4,minmax(0,1fr))}}
@media (max-width:700px){[data-app] .layout{grid-template-columns:minmax(0,1fr)}}
/* Hebrew (?lang=he): right to left, but commands, addresses and the log stay left to right */
[dir="rtl"] input[type=text],[dir="rtl"] .cmd code,[dir="rtl"] #log,[dir="rtl"] .stat .v,[dir="rtl"] #hostinfo{direction:ltr;text-align:left}
[dir="rtl"] .logbar b{margin-right:0;margin-left:auto}
[lang="he"] .final::before{content:"סופי  "}
</style>
</head>
<body>
<header>
  <h1>iperf3 Traffic Generator</h1>
  <span class="ver" id="ver"></span>
  <span class="meta" id="hostinfo">connecting&hellip;</span>
  <span class="spacer"></span>
  <span class="pill" id="status">Idle</span>
  <button id="theme" type="button" title="Theme: Auto">&#9680;</button>
</header>

<div class="layout">
<aside class="card">
 <fieldset id="form">
  <div class="sec">Role of the Jetson (<span id="hostname">Jetson</span>)</div>
  <div class="seg choice">
    <input type="radio" name="mode" value="client" id="mode_client" checked><label for="mode_client">Client<small>connects and runs the test</small></label>
    <input type="radio" name="mode" value="server" id="mode_server"><label for="mode_server">Server<small>waits for a client</small></label>
  </div>
  <div class="hint" id="modehint"></div>

  <div class="sec">Preset</div>
  <select id="preset"><option value="">Custom</option></select>

  <div class="sec">Connection</div>
  <div class="grid2">
    <label class="fld c-only"><span>Server IP</span><input type="text" id="f_host" spellcheck="false" inputmode="decimal"></label>
    <label class="fld"><span>Port</span><input type="text" id="f_port" inputmode="numeric"></label>
  </div>

  <div class="sec c-only-sec">Test</div>
  <div class="seg choice c-only" id="protoseg">
    <input type="radio" name="proto" value="TCP" id="proto_tcp" checked><label for="proto_tcp">TCP<small>max throughput, retransmits</small></label>
    <input type="radio" name="proto" value="UDP" id="proto_udp"><label for="proto_udp">UDP<small>fixed rate, loss &amp; jitter</small></label>
  </div>
  <div class="grid2" style="margin-top:10px">
    <label class="fld c-only"><span>Bandwidth (-b)</span><input type="text" id="f_bw" placeholder="e.g. 14M, 0 = max"></label>
    <label class="fld c-only"><span>Duration s (0 = endless)</span><input type="text" id="f_time" inputmode="numeric"></label>
    <label class="fld c-only adv"><span>Packet length (-l)</span><input type="text" id="f_length" placeholder="e.g. 1300"></label>
    <label class="fld c-only adv"><span>Parallel streams (-P)</span><input type="text" id="f_parallel" inputmode="numeric"></label>
    <label class="fld c-only tcp-only adv"><span>TCP MSS (-M)</span><input type="text" id="f_mss" placeholder="e.g. 1300"></label>
    <label class="fld c-only tcp-only adv"><span>TCP window (-w)</span><input type="text" id="f_window" placeholder="e.g. 256K"></label>
    <label class="fld c-only adv"><span>DSCP (-S)</span><select id="f_dscp"></select></label>
    <label class="fld adv"><span>Report every (s)</span><input type="text" id="f_interval" inputmode="decimal"></label>
  </div>
  <button type="button" class="app-only" id="advtoggle" style="margin-top:10px;width:100%;justify-content:center">More options</button>
  <div class="checks" style="margin-top:12px">
    <label class="c-only"><input type="checkbox" id="f_reverse"><span>Reverse (-R)<br><small>the server sends, the Jetson receives</small></span></label>
    <label class="c-only adv"><input type="checkbox" id="f_server_output"><span>Show server's results at the end<br><small>--get-server-output (UDP loss is measured by the receiver)</small></span></label>
    <label class="s-only adv"><input type="checkbox" id="f_one_off"><span>Handle one test, then stop (-1)</span></label>
  </div>
 </fieldset>

  <div class="sec">Command</div>
  <div class="cmd"><code id="cmd">&nbsp;</code><button id="copy" title="Copy command">Copy</button></div>
  <div class="errors" id="errors"></div>

  <div class="actions">
    <button class="big primary" id="start">Start</button>
    <button class="big danger" id="stop" disabled>Stop</button>
  </div>
  <div class="about" id="about"></div>
</aside>

<main>
  <div class="stats">
    <div class="card stat"><div class="k">Current</div><div class="v" id="s_now">&mdash;</div></div>
    <div class="card stat"><div class="k">Average</div><div class="v" id="s_avg">&mdash;</div></div>
    <div class="card stat"><div class="k">Min</div><div class="v" id="s_min">&mdash;</div></div>
    <div class="card stat"><div class="k">Max</div><div class="v" id="s_max">&mdash;</div></div>
    <div class="card stat"><div class="k">Packet loss</div><div class="v" id="s_loss">&mdash;</div></div>
    <div class="card stat"><div class="k">Jitter</div><div class="v" id="s_jitter">&mdash;</div></div>
    <div class="card stat"><div class="k">TCP retransmits</div><div class="v" id="s_retr">&mdash;</div></div>
  </div>

  <div class="chartbar">
    <b>Charts</b>
    <select id="addtype" title="Chart type to add"></select>
    <button id="addchart" type="button">+ Add chart</button>
    <span class="spacer"></span>
    <span class="lbl" id="colslbl">Per row</span>
    <div class="seg mini" id="colsctl">
      <input type="radio" name="cols" value="1" id="cols_1" checked><label for="cols_1">1</label>
      <input type="radio" name="cols" value="2" id="cols_2"><label for="cols_2">2</label>
      <input type="radio" name="cols" value="3" id="cols_3"><label for="cols_3">3</label>
    </div>
  </div>
  <div class="charts" id="charts"></div>
  <div class="card charts-empty" id="chartsempty" hidden>No charts. Press <b>+ Add chart</b>.</div>

  <div class="card final" id="final"></div>

  <div class="card logcard">
    <div class="logbar"><b>Output</b>
      <button type="button" class="app-only" id="logtoggle">Show</button>
      <label><input type="checkbox" id="autoscroll" checked>Auto-scroll</label>
      <button id="savelog">Save log</button>
      <button id="csv">Export CSV</button>
      <button id="clear">Clear</button>
    </div>
    <div id="log"></div>
  </div>
</main>
</div>

<script>
"use strict";
const $ = s => document.querySelector(s);
// ---------------- language (?lang=he inside the app; the Jetson's own screen stays in English) ----------------
const HE_ON = document.documentElement.lang === "he";
const HE = {
  "Role of the Jetson (": "תפקיד ה-Jetson (", "Client": "לקוח", "connects and runs the test": "מתחבר ומריץ את הבדיקה",
  "Server": "שרת", "waits for a client": "מחכה ללקוח", "Preset": "תבנית", "Custom": "מותאם אישית",
  "Connection": "חיבור", "Server IP": "כתובת השרת", "Port": "פורט", "Test": "בדיקה",
  "max throughput, retransmits": "תפוקה מרבית, שידורים חוזרים", "fixed rate, loss & jitter": "קצב קבוע, אובדן וג'יטר",
  "Bandwidth (-b)": "רוחב פס (-b)", "Duration s (0 = endless)": "משך בשניות (0 = ללא הגבלה)",
  "Packet length (-l)": "אורך חבילה (-l)", "Parallel streams (-P)": "זרמים מקבילים (-P)", "TCP window (-w)": "חלון TCP ‏(-w)",
  "Report every (s)": "דיווח כל (שניות)", "Reverse (-R)": "הפוך (-R)",
  "the server sends, the Jetson receives": "השרת שולח, ה-Jetson מקבל",
  "Show server's results at the end": "הצג בסוף את תוצאות השרת",
  "--get-server-output (UDP loss is measured by the receiver)": "‎--get-server-output‏ (אובדן UDP נמדד בצד המקבל)",
  "Handle one test, then stop (-1)": "בדיקה אחת ואז עצירה (-1)", "Command": "פקודה", "Copy": "העתק", "Copied": "הועתק",
  "Copy command": "העתק את הפקודה", "Start": "התחל", "Stop": "עצור", "Current": "עכשיו", "Average": "ממוצע",
  "Min": "מינימום", "Max": "מקסימום", "Packet loss": "אובדן חבילות", "Jitter": "ג'יטר", "TCP retransmits": "שידורים חוזרים TCP",
  "Charts": "גרפים", "+ Add chart": "+ הוסף גרף", "Per row": "בשורה", "No charts. Press": "אין גרפים. לחץ על",
  "Output": "פלט", "Auto-scroll": "גלילה אוטומטית", "Save log": "שמור לוג", "Export CSV": "ייצוא CSV", "Clear": "נקה",
  "connecting…": "מתחבר…", "Idle": "ממתין", "Running": "רץ", "Stopping…": "עוצר…",
  "Disconnected - is iperf_web.py running?": "אין חיבור - האם iperf_web.py רץ?",
  "Version:": "גרסה:", "This page:": "הדף הזה:", "Bandwidth": "רוחב פס", "Lost packets": "חבילות שאבדו",
  "No data - UDP only, measured on the receiving side": "אין נתונים - רק UDP, נמדד בצד המקבל",
  "No data - TCP only, on the sending side (Linux)": "אין נתונים - רק TCP, בצד השולח (Linux)",
  "Waiting for a client to connect…": "מחכה שלקוח יתחבר…", "Press Start to run a test": "לחץ על התחל כדי להריץ בדיקה",
  "No data": "אין נתונים", "packet loss %": "אובדן חבילות %", "packets": "חבילות", "count": "מספר",
  "More options": "אפשרויות נוספות", "Fewer options": "פחות אפשרויות", "Show": "הצג", "Hide": "הסתר",
  "Could not reach the Jetson.": "אין חיבור ל-Jetson.", "Chart type to add": "סוג הגרף להוספה",
  "Change what this chart shows": "שנה את מה שהגרף מציג", "Remove this chart": "הסר את הגרף", "Add a chart": "הוסף גרף",
  "e.g. 14M, 0 = max": "למשל 14M, ‏0 = מרבי", "e.g. 1300": "למשל 1300", "e.g. 256K": "למשל 256K",
};
function tr(s) { return HE_ON && HE[s] ? HE[s] : s; }
function translatePage() {
  if (!HE_ON) return;
  const walk = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT, null, false);
  let n;
  while ((n = walk.nextNode())) {
    const key = n.nodeValue.trim();
    if (key && HE[key]) n.nodeValue = n.nodeValue.replace(key, HE[key]);
  }
  document.querySelectorAll("[placeholder],[title]").forEach(el => {
    for (const a of ["placeholder", "title"]) { const v = el.getAttribute(a); if (v && HE[v]) el.setAttribute(a, HE[v]); }
  });
}

const TEXT_KEYS = ["host","port","bw","time","length","mss","window","parallel","dscp","interval"];
const BOOL_KEYS = ["reverse","server_output","one_off"];
let info = null, epoch = "", since = 0, status = "idle", series = [], runParams = {};
let logStore = [], previewTimer = null, online = true;

async function api(path, body) {
  const opt = body === undefined ? {} :
    {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)};
  const r = await fetch(path, opt);
  return r.json();
}

function readParams() {
  const p = {
    mode: document.querySelector("input[name=mode]:checked").value,
    proto: document.querySelector("input[name=proto]:checked").value,
  };
  for (const k of TEXT_KEYS) p[k] = $("#f_" + k).value.trim();
  for (const k of BOOL_KEYS) p[k] = $("#f_" + k).checked;
  return p;
}

function writeParams(p) {
  if (p.mode) document.querySelector(`input[name=mode][value=${p.mode}]`).checked = true;
  if (p.proto) document.querySelector(`input[name=proto][value=${p.proto}]`).checked = true;
  for (const k of TEXT_KEYS) if (p[k] !== undefined) $("#f_" + k).value = p[k];
  for (const k of BOOL_KEYS) if (p[k] !== undefined) $("#f_" + k).checked = !!p[k];
}

function updateMode() {
  const p = readParams();
  const server = p.mode === "server", udp = p.proto === "UDP";
  document.querySelectorAll(".c-only").forEach(el => {
    const off = server || (el.classList.contains("tcp-only") && udp);
    el.classList.toggle("off", off);
    el.querySelectorAll("input,select").forEach(i => i.disabled = off);
  });
  document.querySelectorAll(".s-only").forEach(el => {
    el.classList.toggle("off", !server);
    el.querySelectorAll("input").forEach(i => i.disabled = !server);
  });
  $("#preset").disabled = server;
  let hint;
  // The page is the same in every browser (also on the PC): it always describes the Jetson's role.
  const pcServer = " Client: the PC is the server (start_server.bat).";
  if (HE_ON) {
    const he = " לקוח: ה-PC הוא השרת (start_server.bat).";
    if (server) hint = "ה-Jetson מחכה שלקוח יתחבר.";
    else if (p.reverse) hint = `${p.host || "השרת"} שולח, ה-Jetson מקבל.` + he;
    else hint = `ה-Jetson שולח אל ${p.host || "השרת"}.` + he;
  }
  else if (server) hint = "The Jetson waits for a client to connect.";
  else if (p.reverse) hint = `${p.host || "the server"} sends traffic, the Jetson receives.` + pcServer;
  else hint = `The Jetson sends traffic to ${p.host || "the server"}.` + pcServer;
  $("#modehint").textContent = hint;
}

function schedulePreview() {
  clearTimeout(previewTimer);
  previewTimer = setTimeout(async () => {
    try {
      const r = await api("/api/preview", readParams());
      $("#cmd").textContent = r.cmd;
      $("#errors").textContent = r.errors.join("\n");
    } catch (e) {}
  }, 120);
}

function onFormChange() { updateMode(); schedulePreview(); }

function applyPreset() {
  const name = $("#preset").value;
  const found = info.presets.find(x => x[0] === name);
  if (!found) return;
  writeParams(Object.assign({mode: "client"}, found[1]));
  onFormChange();
}

function setStatus(st) {
  status = st;
  const pill = $("#status");
  pill.className = "pill " + st;
  const port = (runParams.port || "5201");
  pill.textContent = tr({
    idle: "Idle", running: "Running", stopping: "Stopping…",
    listening: HE_ON ? `השרת מאזין בפורט ${port}` : `Server listening on port ${port}`, offline: "Disconnected - is iperf_web.py running?",
  }[st] || st);
  const busy = st === "running" || st === "listening" || st === "stopping";
  $("#start").disabled = busy || st === "offline";
  $("#stop").disabled = !busy;
  $("#form").disabled = busy;
}

function appendLines(lines) {
  if (!lines.length) return;
  const log = $("#log");
  const frag = document.createDocumentFragment();
  for (const [, text, tag] of lines) {
    const d = document.createElement("div");
    d.textContent = text || " ";
    if (tag) d.className = tag;
    frag.appendChild(d);
    logStore.push(text);
  }
  log.appendChild(frag);
  while (log.childElementCount > 3000) log.firstElementChild.remove();
  if (logStore.length > 20000) logStore.splice(0, 5000);
  if ($("#autoscroll").checked) log.scrollTop = log.scrollHeight;
}

async function poll() {
  try {
    const st = await api(`/api/state?since=${since}&epoch=${encodeURIComponent(epoch)}`);
    if (st.epoch !== epoch) { epoch = st.epoch; $("#log").textContent = ""; logStore = []; }
    since = st.next;
    runParams = st.run_params || {};
    appendLines(st.lines);
    const changed = JSON.stringify(st.series) !== JSON.stringify(series);
    series = st.series;
    for (const k of ["now","avg","min","max","loss","jitter","retr"]) $("#s_" + k).textContent = st.stats[k];
    $("#final").textContent = st.final;
    if (!online) { online = true; }
    const statusChanged = st.status !== status;
    setStatus(st.status);
    if (changed || statusChanged) drawAll();
  } catch (e) {
    online = false;
    setStatus("offline");
  }
  setTimeout(poll, document.hidden ? 2000 : 500);
}

// ---------------- charts ----------------
const CHART_TYPES = {
  bw:     {title: "Bandwidth",       unit: "Mbps",    color: "--chart-bw",     get: p => p[2]},
  loss:   {title: "Packet loss",     unit: "%",       color: "--chart-loss",   get: p => p[3], pct: true,
           empty: "No data - UDP only, measured on the receiving side"},
  jitter: {title: "Jitter",          unit: "ms",      color: "--chart-jitter", get: p => p[4],
           empty: "No data - UDP only, measured on the receiving side"},
  lost:   {title: "Lost packets",    unit: "packets", color: "--chart-lost",   get: p => p[3] === null ? null : p[5], bars: true,
           empty: "No data - UDP only, measured on the receiving side"},
  retr:   {title: "TCP retransmits", unit: "count",   color: "--chart-retr",   get: p => p[7] == null ? null : p[7], bars: true,
           empty: "No data - TCP only, on the sending side (Linux)"},
};
const CHART_KEYS = Object.keys(CHART_TYPES);
const MAX_CHARTS = 6, CHARTS_STORE = "iperf_web.charts";
let chartCfg = {cols: 1, charts: [{id: 1, type: "bw"}]};
let chartViews = [], chartObserver = null, drawQueued = false;

function loadChartCfg() {
  try {
    const c = JSON.parse(localStorage.getItem(CHARTS_STORE) || "null");
    if (c && Array.isArray(c.charts)) {
      const charts = c.charts.filter(x => x && CHART_TYPES[x.type]).slice(0, MAX_CHARTS)
        .map((x, i) => ({id: i + 1, type: x.type}));
      chartCfg = {cols: [1, 2, 3].includes(c.cols) ? c.cols : 1, charts};
    }
  } catch (e) {}
}
function saveChartCfg() {
  try { localStorage.setItem(CHARTS_STORE, JSON.stringify(chartCfg)); } catch (e) {}
}
function nextChartId() { return chartCfg.charts.reduce((m, x) => Math.max(m, x.id), 0) + 1; }

function typeSelect(selected) {
  const sel = document.createElement("select");
  for (const k of CHART_KEYS) sel.add(new Option(tr(CHART_TYPES[k].title), k, false, k === selected));
  return sel;
}

function renderCharts() {
  const box = $("#charts");
  if (chartObserver) chartObserver.disconnect();
  box.textContent = "";
  chartViews = [];
  box.style.setProperty("--cols", Math.max(1, Math.min(chartCfg.cols, chartCfg.charts.length)));
  box.classList.toggle("multi", chartCfg.cols > 1 && chartCfg.charts.length > 1);
  for (const cfg of chartCfg.charts) {
    const t = CHART_TYPES[cfg.type];
    const card = document.createElement("div");
    card.className = "card chart";
    const head = document.createElement("div");
    head.className = "chart-head";
    const sel = typeSelect(cfg.type);
    sel.title = tr("Change what this chart shows");
    sel.onchange = () => { cfg.type = sel.value; saveChartCfg(); renderCharts(); };
    const key = document.createElement("span");
    key.className = "key";
    key.style.setProperty("--kc", `var(${t.color})`);
    key.innerHTML = "<i></i>";
    key.append(tr(t.unit));
    const lossKey = document.createElement("span");
    lossKey.className = "key loss";
    lossKey.hidden = true;
    lossKey.innerHTML = "<i></i>";
    lossKey.append(tr("packet loss %"));
    const spacer = document.createElement("span");
    spacer.className = "spacer";
    const del = document.createElement("button");
    del.type = "button"; del.className = "del"; del.title = tr("Remove this chart"); del.textContent = "✕";
    del.onclick = () => {
      chartCfg.charts = chartCfg.charts.filter(x => x !== cfg);
      saveChartCfg(); renderCharts();
    };
    head.append(sel, key, lossKey, spacer, del);
    const wrap = document.createElement("div");
    wrap.className = "canvas-wrap";
    const canvas = document.createElement("canvas");
    wrap.appendChild(canvas);
    card.append(head, wrap);
    box.appendChild(card);
    chartViews.push({cfg, canvas, lossKey});
  }
  $("#chartsempty").hidden = chartCfg.charts.length > 0;
  $("#addchart").disabled = chartCfg.charts.length >= MAX_CHARTS;
  $("#addchart").title = chartCfg.charts.length >= MAX_CHARTS ? `Up to ${MAX_CHARTS} charts` : tr("Add a chart");
  const used = new Set(chartCfg.charts.map(x => x.type));
  $("#addtype").value = CHART_KEYS.find(k => !used.has(k)) || "bw";
  const colsInput = document.querySelector(`input[name=cols][value="${chartCfg.cols}"]`);
  if (colsInput) colsInput.checked = true;
  if (!chartObserver) chartObserver = new ResizeObserver(queueDraw);
  box.querySelectorAll(".canvas-wrap").forEach(w => chartObserver.observe(w));
  drawAll();
}

function queueDraw() {
  if (drawQueued) return;
  drawQueued = true;
  requestAnimationFrame(() => { drawQueued = false; drawAll(); });
}
function drawAll() { for (const v of chartViews) drawChart(v); }

function niceCeil(x) {
  if (x <= 0) return 1;
  const e = Math.pow(10, Math.floor(Math.log10(x)));
  for (const s of [1, 2, 2.5, 5, 10]) if (s * e >= x - 1e-9) return s * e;
  return 10 * e;
}
function fmt(v) { return v >= 100 || Number.isInteger(v) ? String(Math.round(v)) : v.toFixed(v < 1 ? 2 : 1); }

function drawChart(view) {
  const cv = view.canvas, t = CHART_TYPES[view.cfg.type], css = getComputedStyle(document.documentElement);
  const col = n => css.getPropertyValue(n).trim();
  const dpr = window.devicePixelRatio || 1;
  const w = cv.clientWidth, h = cv.clientHeight;
  if (w < 50 || h < 50) return;
  cv.width = Math.round(w * dpr); cv.height = Math.round(h * dpr);
  const c = cv.getContext("2d");
  c.setTransform(dpr, 0, 0, dpr, 0, 0);
  c.clearRect(0, 0, w, h);
  const s = series;
  const isBw = view.cfg.type === "bw";
  const hasLoss = isBw && s.some(p => p[3] !== null);
  view.lossKey.hidden = !hasLoss;
  const message = text => {
    c.fillStyle = col("--axis"); c.textAlign = "center"; c.textBaseline = "middle";
    c.font = "13px Segoe UI, system-ui, sans-serif";
    const lines = [""];
    for (const word of text.split(" ")) {  // wrap to the chart width
      const tryLine = lines[lines.length - 1] ? lines[lines.length - 1] + " " + word : word;
      if (c.measureText(tryLine).width > w - 24 && lines[lines.length - 1]) lines.push(word);
      else lines[lines.length - 1] = tryLine;
    }
    lines.forEach((ln, i) => c.fillText(ln, w / 2, h / 2 + (i - (lines.length - 1) / 2) * 18));
  };
  if (!s.length) {
    message(tr(status === "listening" ? "Waiting for a client to connect…" : "Press Start to run a test"));
    return;
  }
  const vals = s.map(t.get);
  const real = vals.filter(v => v !== null && v !== undefined);
  if (!real.length) { message(tr(t.empty || "No data")); return; }

  c.font = "11px Segoe UI, system-ui, sans-serif";
  const color = col(t.color);
  const ml = 54, mr = hasLoss ? 44 : 12, mt = 10, mb = 26;
  const pw = w - ml - mr, ph = h - mt - mb;
  const ivl = parseFloat(runParams.interval) || 1;
  const x0 = s[0][0], x1 = Math.max(s[s.length - 1][1], x0 + 10 * ivl);
  let ymax = niceCeil(Math.max(...real) * 1.1);
  if (t.pct) ymax = Math.min(ymax, 100);
  if (t.bars) ymax = Math.max(ymax, 5);
  const X = v => ml + (v - x0) / (x1 - x0) * pw;
  const Y = (v, top) => mt + ph - (Math.min(v, top) / top) * ph;

  c.lineWidth = 1;
  c.textBaseline = "middle";
  for (let i = 0; i <= 5; i++) {
    const yv = ymax * i / 5, y = Math.round(Y(yv, ymax)) + .5;
    c.strokeStyle = col("--grid"); c.beginPath(); c.moveTo(ml, y); c.lineTo(ml + pw, y); c.stroke();
    c.fillStyle = col("--axis"); c.textAlign = "right"; c.fillText(fmt(yv) + (t.pct ? "%" : ""), ml - 8, y);
    if (hasLoss) { c.fillStyle = col("--chart-loss"); c.textAlign = "left"; c.fillText(20 * i + "%", ml + pw + 8, y); }
  }
  const xstep = niceCeil((x1 - x0) / 8);
  c.textAlign = "center"; c.textBaseline = "top"; c.fillStyle = col("--axis");
  for (let tt = Math.ceil(x0 / xstep) * xstep; tt <= x1 + 1e-9; tt += xstep) {
    c.fillText(fmt(tt) + "s", X(tt), mt + ph + 7);
  }
  c.save(); c.translate(13, mt + ph / 2); c.rotate(-Math.PI / 2); c.textAlign = "center"; c.textBaseline = "middle";
  c.fillText(tr(t.unit), 0, 0); c.restore();

  if (t.bars) {
    // one bar per interval (counts)
    c.fillStyle = color;
    s.forEach((p, i) => {
      const v = vals[i];
      if (v === null || v === undefined || v <= 0) return;
      const xa = X(p[0]), xb = X(p[1]);
      const bw = Math.max(1, (xb - xa) * 0.7), y = Y(v, ymax);
      c.fillRect(xa + (xb - xa - bw) / 2, y, bw, mt + ph - y);
    });
    return;
  }

  // line (broken where there is no value) + light area under it
  const segments = [];
  let cur = [];
  s.forEach((p, i) => {
    const v = vals[i];
    if (v === null || v === undefined) { if (cur.length) segments.push(cur); cur = []; return; }
    cur.push([X(p[1]), Y(v, ymax)]);
  });
  if (cur.length) segments.push(cur);
  for (const seg of segments) {
    c.beginPath();
    seg.forEach(([x, y], i) => i ? c.lineTo(x, y) : c.moveTo(x, y));
    c.lineTo(seg[seg.length - 1][0], mt + ph); c.lineTo(seg[0][0], mt + ph); c.closePath();
    if (isBw) { c.fillStyle = col("--chart-fill"); c.fill(); }
    else { c.globalAlpha = 0.12; c.fillStyle = color; c.fill(); c.globalAlpha = 1; }
    c.beginPath();
    seg.forEach(([x, y], i) => i ? c.lineTo(x, y) : c.moveTo(x, y));
    c.strokeStyle = color; c.lineWidth = 2; c.lineJoin = "round"; c.stroke();
  }
  const lastSeg = segments[segments.length - 1], last = lastSeg[lastSeg.length - 1];
  c.beginPath(); c.arc(last[0], last[1], 3.5, 0, 7); c.fillStyle = color; c.fill();

  if (hasLoss) {
    c.beginPath(); let started = false;
    for (const p of s) {
      if (p[3] === null) continue;
      const x = X(p[1]), y = Y(Math.min(p[3], 100), 100);
      started ? c.lineTo(x, y) : c.moveTo(x, y); started = true;
    }
    c.setLineDash([5, 3]); c.strokeStyle = col("--chart-loss"); c.lineWidth = 1.5; c.stroke(); c.setLineDash([]);
  }
}

// ---------------- theme ----------------
const THEMES = {
  auto:  {icon: "◐", label: "Auto (follows the system)", next: "light"},
  light: {icon: "☀", label: "Light", next: "dark"},
  dark:  {icon: "☾", label: "Dark", next: "auto"},
};
function currentTheme() { return document.documentElement.dataset.theme || "auto"; }
function showTheme() {
  const t = THEMES[currentTheme()] || THEMES.auto;
  $("#theme").textContent = t.icon;
  $("#theme").title = `Theme: ${t.label}. Click to change`;
}
function setTheme(name) {
  if (name === "auto") delete document.documentElement.dataset.theme;
  else document.documentElement.dataset.theme = name;
  try { localStorage.setItem("iperf_web.theme", name); } catch (e) {}
  showTheme();
  drawAll();
}

// ---------------- files ----------------
function stamp() {
  const d = new Date(), z = n => String(n).padStart(2, "0");
  return `${d.getFullYear()}${z(d.getMonth() + 1)}${z(d.getDate())}_${z(d.getHours())}${z(d.getMinutes())}${z(d.getSeconds())}`;
}
function download(name, text, type) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([text], {type}));
  a.download = name; document.body.appendChild(a); a.click();
  setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 500);
}
function copyText(text) {
  if (navigator.clipboard && window.isSecureContext) return navigator.clipboard.writeText(text);
  const t = document.createElement("textarea");
  t.value = text; t.style.position = "fixed"; t.style.opacity = "0";
  document.body.appendChild(t); t.select(); document.execCommand("copy"); t.remove();
}

// ---------------- init ----------------
async function init() {
  try { info = await api("/api/info"); }
  catch (e) { setStatus("offline"); setTimeout(init, 2000); return; }
  for (const [name] of info.presets) $("#preset").add(new Option(name, name));
  for (const d of info.dscp) $("#f_dscp").add(new Option(d, d));
  writeParams(info.params);
  $("#hostname").textContent = info.hostname;
  const ips = info.ips.map(x => x[1]).join(", ");
  $("#hostinfo").textContent = `${info.hostname}${ips ? " · " + ips : ""}`;
  const about = $("#about");
  about.innerHTML = "";
  const line = (k, v) => { const d = document.createElement("div"); d.innerHTML = `<b></b> `; d.firstChild.textContent = k; d.append(v); about.appendChild(d); };
  const av = info.app_version || {};
  if (av.version && av.version !== "unknown") {
    $("#ver").textContent = "v" + av.version + (av.dev ? " dev" : "");
    const tip = [];
    if (av.commit) tip.push("commit " + av.commit);
    if (av.changes === "uncommitted") tip.push("with uncommitted changes");
    if (av.dev) tip.push("running from the repo, not deployed");
    $("#ver").title = "Version " + av.version + (tip.length ? " (" + tip.join(", ") + ")" : "");
  }
  line(tr("Version:"), (av.version || "unknown") + (av.commit ? ` (commit ${av.commit}${av.changes === "uncommitted" ? ", uncommitted changes" : ""})` : "") + (av.dev ? " (dev)" : ""));
  line("iperf3:", info.version + (info.live ? "" : " (output may appear only at the end)"));
  if (info.ips.length) line(tr("This page:"), info.ips.map(x => `http://${x[1]}:${info.web_port}`).join("  "));

  document.querySelectorAll("#form input, #form select:not(#preset)").forEach(el => {
    el.addEventListener("input", onFormChange); el.addEventListener("change", onFormChange);
  });
  document.querySelectorAll("#form input[type=text], #form select:not(#preset), #protoseg input").forEach(el =>
    el.addEventListener("input", () => { $("#preset").value = ""; }));
  $("#preset").addEventListener("change", applyPreset);
  $("#start").onclick = async () => {
    $("#errors").textContent = "";
    $("#start").disabled = true;
    try {
      const r = await api("/api/start", readParams());
      if (!r.ok) { $("#errors").textContent = r.errors.join("\n"); $("#start").disabled = false; }
    } catch (e) { $("#errors").textContent = tr("Could not reach the Jetson."); $("#start").disabled = false; }
  };
  $("#stop").onclick = () => api("/api/stop", {}).catch(() => {});
  $("#copy").onclick = () => { copyText($("#cmd").textContent); $("#copy").textContent = tr("Copied"); setTimeout(() => $("#copy").textContent = tr("Copy"), 1200); };
  $("#clear").onclick = () => { $("#log").textContent = ""; logStore = []; };
  $("#savelog").onclick = () => download(`iperf3_log_${stamp()}.txt`, logStore.join("\r\n") + "\r\n", "text/plain");
  $("#csv").onclick = () => {
    const rows = ["start_s,end_s,bandwidth_mbps,loss_pct,jitter_ms,lost,total,tcp_retransmits"];
    for (const p of series) rows.push([p[0], p[1], p[2], p[3] === null ? "" : p[3].toFixed(3),
      p[4] === null ? "" : p[4].toFixed(3), p[3] === null ? "" : p[5], p[3] === null ? "" : p[6],
      p[7] == null ? "" : p[7]].join(","));
    download(`iperf3_data_${stamp()}.csv`, rows.join("\r\n") + "\r\n", "text/csv");
  };
  window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", drawAll);
  updateMode(); schedulePreview();
  poll();
}

// Theme and charts work even before the Jetson answers.
translatePage();
if (document.documentElement.dataset.app) {
  const root = document.documentElement;
  $("#advtoggle").onclick = () => {
    const on = root.classList.toggle("showadv");
    $("#advtoggle").textContent = tr(on ? "Fewer options" : "More options");
  };
  $(".logcard").classList.add("folded");
  $("#logtoggle").onclick = () => {
    const folded = $(".logcard").classList.toggle("folded");
    $("#logtoggle").textContent = tr(folded ? "Show" : "Hide");
    if (!folded) $("#log").scrollTop = $("#log").scrollHeight;
  };
}
showTheme();
$("#theme").onclick = () => setTheme(THEMES[currentTheme()].next);
for (const k of CHART_KEYS) $("#addtype").add(new Option(tr(CHART_TYPES[k].title), k));
$("#addchart").onclick = () => {
  if (chartCfg.charts.length >= MAX_CHARTS) return;
  chartCfg.charts.push({id: nextChartId(), type: $("#addtype").value || "bw"});
  saveChartCfg(); renderCharts();
};
document.querySelectorAll("input[name=cols]").forEach(el => el.addEventListener("change", () => {
  chartCfg.cols = parseInt(el.value, 10) || 1; saveChartCfg(); renderCharts();
}));
loadChartCfg();
renderCharts();
init();
</script>
</body>
</html>
"""

if __name__ == "__main__":
    main()
