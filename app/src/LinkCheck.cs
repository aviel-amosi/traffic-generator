// Link check: the Jetson sends numbered UDP packets with known contents (video_stream/jetson/udp_check.py)
// to this PC's address in the active profile, and every packet is compared here byte by byte.
//
// A video stream can only show packets that never came (the RTP numbers). When a link changes or cuts
// packets that still arrive, the picture breaks while "lost" stays 0. This shows it per packet size:
// whole, changed, cut short, lost; and a size above which nothing passes points to the link's MTU.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.Linq;
using System.Net;
using System.Net.Sockets;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;

namespace TrafficGenerator
{
    static class LinkCheck
    {
        public static string Cmd;      // --link-check-cmd CMD (tests): run this instead of the Jetson's udp_check.py over SSH
        static readonly CultureInfo Inv = CultureInfo.InvariantCulture;
        static readonly int[] DefaultSizes = { 200, 600, 1000, 1200, 1328, 1400, 1472, 2000 };

        class Run
        {
            public int Id;
            public string Phase = "starting";            // starting, running, ended
            public string Error, Host = "", Profile = "";
            public DateTime Started = DateTime.Now;
            public int Port, Count, Rate;
            public int[] Sizes;
            public volatile bool StopAsked;
            public Process Proc, Helper;
            public readonly List<object> Lines = new List<object>();
            public List<object> Rows = new List<object>();
            public Dictionary<string, object> Totals = new Dictionary<string, object>();
            public int Received;                           // so far, for the window while it runs
        }

        // What one packet turned out to be.
        enum Got { Whole, Changed, Cut }

        static readonly object gate = new object();
        static Run cur;
        static int nextId;

        public static bool Running { get { Run r; lock (gate) r = cur; return r != null && r.Phase != "ended"; } }

        public static Dictionary<string, object> State()
        {
            Run r;
            lock (gate) r = cur;
            var d = new Dictionary<string, object>();
            d["ok"] = true;
            if (r == null) { d["phase"] = "idle"; return d; }
            lock (r)
            {
                d["id"] = r.Id; d["phase"] = r.Phase; d["error"] = r.Error; d["started"] = r.Started.ToString("o");
                d["host"] = r.Host; d["profile"] = r.Profile; d["port"] = r.Port; d["count"] = r.Count; d["rate"] = r.Rate;
                d["sizes"] = r.Sizes; d["received"] = r.Received;
                d["rows"] = r.Rows.ToArray(); d["totals"] = new Dictionary<string, object>(r.Totals); d["lines"] = r.Lines.ToArray();
                // how long it takes, for the window's progress bar
                d["seconds"] = Math.Round(r.Sizes.Length * (double)r.Count / r.Rate, 1);
            }
            return d;
        }

        static void Push()
        {
            var ev = new Dictionary<string, object>();
            ev["type"] = "linkcheck";
            ev["state"] = State();
            Hub.Broadcast(ev);
        }

        static void Say(Run r, string text, string color)
        {
            lock (r) { r.Lines.Add(new Dictionary<string, object> { { "t", text }, { "c", color ?? "" } }); if (r.Lines.Count > 200) r.Lines.RemoveAt(0); }
        }

        // null when it started (it then reports by events); else why not, with the HTTP code.
        public static string Start(Dictionary<string, object> b, out int code)
        {
            code = 400;
            var r = new Run();
            r.Port = Json.Int(b, "port", 5004);
            r.Count = Json.Int(b, "count", 150);
            r.Rate = Json.Int(b, "rate", 100);
            if (r.Port < 1024 || r.Port > 65535) return "The port must be between 1024 and 65535.";
            if (r.Count < 10 || r.Count > 2000) return "The number of packets per size must be between 10 and 2000.";
            if (r.Rate < 10 || r.Rate > 2000) return "The rate must be between 10 and 2000 packets per second.";
            string sizes = Json.Str(b, "sizes");
            if (string.IsNullOrEmpty(sizes)) r.Sizes = DefaultSizes;
            else
            {
                if (!Regex.IsMatch(sizes, @"^\d{2,4}(,\d{2,4}){0,15}$")) return "Bad packet sizes.";
                r.Sizes = sizes.Split(',').Select(x => int.Parse(x, Inv)).ToArray();
                if (r.Sizes.Any(x => x < 16 || x > 8000)) return "Packet sizes must be between 16 and 8000 bytes.";
            }
            // Not under gate: Video.Start asks Running under its own lock (the two locks are never nested this way round).
            if (Video.Busy) { code = 409; return "Stop the video first: both use the same UDP port."; }
            lock (gate)
            {
                if (cur != null && cur.Phase != "ended") { code = 409; return "A link check is already running."; }
                Job j = Jobs.Current;
                if (j != null && j.Running && j.Kind == "setup") { code = 409; return "Wait for the network setup to finish."; }
                r.Id = ++nextId;
                cur = r;
            }
            Log.Write("link check " + r.Id + ": " + r.Count + " packets of " + string.Join(",", r.Sizes) + " at " + r.Rate + "/s, port " + r.Port);
            var t = new Thread(delegate ()
            {
                try { Execute(r); }
                catch (Exception e) { Log.Write("link check: " + e); lock (r) { if (r.Error == null) r.Error = "The link check failed: " + e.Message; } }
                lock (r) r.Phase = "ended";
                Log.Write("link check " + r.Id + " ended" + (r.Error != null ? ": " + r.Error : ""));
                Push();
            });
            t.IsBackground = true;
            t.Start();
            code = 200;
            return null;
        }

        public static void Stop()
        {
            Run r;
            lock (gate) r = cur;
            if (r == null || r.Phase == "ended") return;
            r.StopAsked = true;
            foreach (Process p in new[] { r.Proc, r.Helper })
                try { if (p != null && !p.HasExited) Jobs.KillTree(p.Id); } catch { }
        }

        static void Execute(Run r)
        {
            Push();
            bool real = Cmd == null;
            string addr = "", host = "127.0.0.1";
            if (real)
            {
                string profile;
                string why = Video.Target(() => r.StopAsked, out addr, out host, out profile);
                lock (r) { r.Host = host; r.Profile = profile; }
                if (r.StopAsked) return;
                if (why != null) { lock (r) r.Error = why; return; }
                string output;
                int c = Video.Exec("ssh", "-n " + Video.SshOptions(addr) + " jetson \"" + Video.StopLeftovers + "test -f video_stream/udp_check.py && echo HAVE=1 || echo HAVE=0\"", 25000, out output, p => r.Helper = p);
                if (r.StopAsked) return;
                if (c < 0 || c == 255 || !output.Contains("HAVE=")) { lock (r) r.Error = "No SSH connection to the Jetson (" + addr + ")."; return; }
                if (!output.Contains("HAVE=1")) { lock (r) r.Error = "The link check is missing on the Jetson. Press Deploy on the Jetson page, then try again."; return; }
            }
            else lock (r) r.Host = host;

            var sock = new Socket(AddressFamily.InterNetwork, SocketType.Dgram, ProtocolType.Udp);
            try
            {
                sock.ReceiveBufferSize = 8 * 1024 * 1024;
                Video.NoReset(sock);
                try { sock.Bind(new IPEndPoint(IPAddress.Any, r.Port)); }
                catch (SocketException) { lock (r) r.Error = "UDP port " + r.Port + " is in use on this PC. Close the other video receiver first."; return; }

                string args = "--host " + host + " --port " + r.Port + " --count " + r.Count + " --rate " + r.Rate + " --sizes " + string.Join(",", r.Sizes);
                ProcessStartInfo psi;
                if (real) psi = new ProcessStartInfo("ssh", Video.SshOptions(addr) + " jetson \"exec python3 -u video_stream/udp_check.py " + args + "\"");
                else
                {
                    string cmd = Cmd.Trim(), exe, rest;
                    if (cmd.StartsWith("\"")) { int q = cmd.IndexOf('"', 1); exe = cmd.Substring(1, q - 1); rest = cmd.Substring(q + 1); }
                    else { int sp = cmd.IndexOf(' '); exe = sp < 0 ? cmd : cmd.Substring(0, sp); rest = sp < 0 ? "" : cmd.Substring(sp); }
                    psi = new ProcessStartInfo(exe, rest.Trim() + " " + args);
                }
                psi.UseShellExecute = false; psi.CreateNoWindow = true;
                psi.RedirectStandardInput = true; psi.RedirectStandardOutput = true; psi.RedirectStandardError = true;
                psi.StandardOutputEncoding = new UTF8Encoding(false);
                r.Proc = Process.Start(psi);
                KillOnExitJob.Add(r.Proc);
                lock (r) r.Phase = "running";
                Push();

                string resultLine = null;
                var outT = new Thread(delegate ()
                {
                    try
                    {
                        string line;
                        while ((line = r.Proc.StandardOutput.ReadLine()) != null)
                            if (line.StartsWith("RESULT ")) resultLine = line.Substring(7);
                            else if (line.Trim() != "") Say(r, line.TrimEnd(), "");
                    }
                    catch { }
                });
                var errT = new Thread(delegate ()
                {
                    try { string line; while ((line = r.Proc.StandardError.ReadLine()) != null) if (line.Trim() != "") Say(r, line.TrimEnd(), "DarkGray"); }
                    catch { }
                });
                outT.IsBackground = errT.IsBackground = true;
                outT.Start(); errT.Start();

                // Receive until the sender ended and nothing came for a while (late packets are still counted).
                var got = new Dictionary<long, Got>();
                var sizeOf = new Dictionary<long, int>();
                long unrecognized = 0, duplicates = 0, reordered = 0, changedBytes = 0, maxSeq = -1;
                var buf = new byte[65536];
                EndPoint from = new IPEndPoint(IPAddress.Any, 0);
                var clock = Stopwatch.StartNew();
                double limit = r.Sizes.Length * (double)r.Count / r.Rate + 60, lastPacket = 0, exitedAt = -1, lastPush = 0;
                try { Video.timeBeginPeriod(1); } catch { }
                while (!r.StopAsked)
                {
                    double now = clock.Elapsed.TotalSeconds;
                    if (exitedAt < 0 && r.Proc.HasExited) exitedAt = now;
                    if (exitedAt >= 0 && now - Math.Max(exitedAt, lastPacket) > 1.5) break;
                    if (now > limit) { lock (r) r.Error = "The link check took too long and was stopped."; break; }
                    if (now - lastPush > 1) { lastPush = now; lock (r) r.Received = got.Count; Push(); }
                    if (!sock.Poll(100000, SelectMode.SelectRead)) continue;
                    int n;
                    try { n = sock.ReceiveFrom(buf, 0, buf.Length, SocketFlags.None, ref from); }
                    catch (SocketException) { continue; }
                    lastPacket = clock.Elapsed.TotalSeconds;
                    if (n < 16 || buf[0] != (byte)'T' || buf[1] != (byte)'G' || buf[2] != (byte)'L' || buf[3] != (byte)'C') { unrecognized++; continue; }
                    long seq = ((long)buf[4] << 24) + (buf[5] << 16) + (buf[6] << 8) + buf[7];
                    int size = (buf[8] << 8) | buf[9];
                    if (got.ContainsKey(seq)) { duplicates++; continue; }
                    if (seq < maxSeq) reordered++; else maxSeq = seq;
                    Got g;
                    if (n < size) g = Got.Cut;
                    else
                    {
                        int bad = n > size ? n - size : 0;
                        if (buf[12] != 0 || buf[13] != 0 || buf[14] != 0 || buf[15] != 0) bad++;
                        int k = (int)((seq * 7) & 0xFF);
                        for (int i = 16; i < size; i++) if (buf[i] != (byte)((k + i) & 0xFF)) bad++;
                        g = bad > 0 ? Got.Changed : Got.Whole;
                        changedBytes += bad;
                    }
                    got[seq] = g;
                    sizeOf[seq] = size;
                }
                try { Video.timeEndPeriod(1); } catch { }
                if (r.StopAsked) { lock (r) if (r.Error == null) r.Error = "Stopped."; }
                try { if (!r.Proc.HasExited) Jobs.KillTree(r.Proc.Id); } catch { }
                outT.Join(2000);
                int exit = -1;
                try { r.Proc.WaitForExit(2000); exit = r.Proc.ExitCode; } catch { }

                // Per size, from what the sender says it sent (the packet numbers of each size).
                var result = resultLine == null ? null : Json.ParseObject(resultLine);
                var rows = new List<object>();
                long whole = 0, changed = 0, cut = 0, lost = 0, sent = 0;
                foreach (object o in Json.Arr(result, "sizes"))
                {
                    var sz = Json.Obj(o);
                    long first = Json.Int(sz, "first", 0), last = Json.Int(sz, "last", -1);
                    var row = new Dictionary<string, object>();
                    row["size"] = Json.Int(sz, "size", 0);
                    int sentHere = Json.Int(sz, "sent", 0);
                    long w = 0, ch = 0, ct = 0, rec = 0;
                    for (long q = first; q <= last; q++)
                    {
                        Got g;
                        if (!got.TryGetValue(q, out g)) continue;
                        rec++;
                        if (g == Got.Whole) w++; else if (g == Got.Changed) ch++; else ct++;
                    }
                    row["sent"] = sentHere; row["received"] = rec; row["whole"] = w; row["changed"] = ch; row["cut"] = ct;
                    row["lost"] = Math.Max(0, sentHere - rec);
                    row["lost_pct"] = sentHere > 0 ? Math.Round(100.0 * Math.Max(0, sentHere - rec) / sentHere, 2) : 0.0;
                    row["send_errors"] = Json.Int(sz, "errors", 0);
                    row["planted"] = new Dictionary<string, object> { { "changed", Json.Int(sz, "changed", 0) }, { "cut", Json.Int(sz, "cut", 0) }, { "dropped", Json.Int(sz, "dropped", 0) } };
                    rows.Add(row);
                    whole += w; changed += ch; cut += ct; sent += sentHere; lost += Math.Max(0, sentHere - rec);
                }
                lock (r)
                {
                    r.Rows = rows;
                    r.Received = got.Count;
                    r.Totals["sent"] = sent; r.Totals["received"] = got.Count; r.Totals["whole"] = whole; r.Totals["changed"] = changed;
                    r.Totals["cut"] = cut; r.Totals["lost"] = lost; r.Totals["duplicates"] = duplicates; r.Totals["reordered"] = reordered;
                    r.Totals["unrecognized"] = unrecognized; r.Totals["changed_bytes"] = changedBytes;
                    if (result == null && r.Error == null)
                        r.Error = got.Count == 0 && exit != 0
                            ? "The link check on the Jetson did not run (exit code " + exit + ")."
                            : "The Jetson's link check ended without its summary (exit code " + exit + ").";
                }
                Log.Write(string.Format(Inv, "link check {0}: sent {1}, whole {2}, changed {3}, cut {4}, lost {5}, duplicates {6}, unrecognized {7}",
                                        r.Id, sent, whole, changed, cut, lost, duplicates, unrecognized));
            }
            finally
            {
                try { sock.Close(); } catch { }
            }
        }
    }
}
