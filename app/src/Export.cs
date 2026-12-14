// History: network setups (setup_network logs), iperf tests (Recorder) and video sessions (the CSV files
// of pc_receiver.bat on this PC, and of the Jetson's receiver and sender, copied over SSH).
// Each can be shown as text and exported to .txt; everything together to one Excel workbook.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Windows.Forms;

namespace TrafficGenerator
{
    static class Export
    {
        public static string TestPath;   // --export-to DIR (tests): files go there, without the Save As window
        static readonly HashSet<string> exported = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        static readonly CultureInfo Inv = CultureInfo.InvariantCulture;

        static string SetupDir { get { return Path.Combine(App.WindowsDir, "logs"); } }
        static string PcVideoDir { get { return Path.Combine(App.Root, @"video_stream\windows\logs"); } }
        public static string JetsonVideoDir { get { return Path.Combine(Recorder.Dir, "jetson_video"); } }

        // ------------------------------------------------------------ names -> files
        public static string Resolve(string name)
        {
            if (name == null) return null;
            string dir = null;
            if (Regex.IsMatch(name, @"^setup_network_[0-9_-]+\.log$")) dir = SetupDir;
            else if (Regex.IsMatch(name, @"^iperf_[0-9_-]+_[A-Za-z0-9-]+\.json$")) dir = Recorder.Dir;
            else if (Regex.IsMatch(name, @"^pc_rx_[0-9_-]+\.csv$")) dir = PcVideoDir;
            else if (Regex.IsMatch(name, @"^jetson_(rx|tx)_[0-9_-]+\.csv$")) dir = JetsonVideoDir;
            if (dir == null) return null;
            string f = Path.Combine(dir, name);
            return File.Exists(f) ? f : null;
        }

        static string Kind(string name)
        {
            if (name.StartsWith("setup_network_")) return "setup";
            if (name.StartsWith("iperf_")) return "iperf";
            return "video";
        }

        // ------------------------------------------------------------ the list
        public static List<Dictionary<string, object>> Items()
        {
            var list = new List<Dictionary<string, object>>();
            foreach (var s in Setups(50))
            {
                var e = new Dictionary<string, object>();
                e["kind"] = "setup"; e["name"] = s.Name; e["time"] = s.Time.ToString("yyyy-MM-dd HH:mm");
                e["sort"] = s.Time.ToString("yyyy-MM-dd HH:mm:ss");
                e["profile"] = s.Profile; e["verdict"] = s.Verdict;
                list.Add(e);
            }
            foreach (var t in Tests())
            {
                var e = new Dictionary<string, object>();
                e["kind"] = "iperf"; e["name"] = t.Name; e["time"] = t.Start.Length >= 16 ? t.Start.Substring(0, 16) : t.Start;
                e["sort"] = t.Start; e["profile"] = t.Profile; e["status"] = t.Status;
                e["proto"] = t.Proto; e["bw"] = t.Bw; e["dir"] = t.Direction;
                e["avg"] = t.Avg; e["loss"] = t.LossPct; e["retr"] = t.Retr;
                list.Add(e);
            }
            foreach (var v in Videos())
            {
                var e = new Dictionary<string, object>();
                e["kind"] = "video"; e["name"] = v.Name; e["time"] = v.Started.Length >= 16 ? v.Started.Substring(0, 16) : v.Started;
                e["sort"] = v.Started; e["side"] = v.Side; e["avg"] = v.AvgMbps; e["lost"] = v.Sum("lost");
                e["done"] = v.Done; e["seconds"] = v.Rows.Count;
                list.Add(e);
            }
            return list.OrderByDescending(e => (string)e["sort"]).ToList();
        }

        // ------------------------------------------------------------ network setups
        class Setup
        {
            public string Name, File, Profile = "", Verdict = "", Adapter = "", PcAddr = "", JetsonAddr = "";
            public DateTime Time;
            public List<string[]> Checks = new List<string[]>();   // result, name, detail
        }

        static List<Setup> Setups(int max)
        {
            var list = new List<Setup>();
            if (!Directory.Exists(SetupDir)) return list;
            foreach (var f in new DirectoryInfo(SetupDir).GetFiles("setup_network_*.log").OrderByDescending(x => x.Name).Take(max))
            {
                var s = new Setup { Name = f.Name, File = f.FullName, Time = f.LastWriteTime };
                Match mt = Regex.Match(f.Name, @"(\d{4}-\d\d-\d\d)_(\d\d)(\d\d)(\d\d)");
                DateTime dt;
                if (mt.Success && DateTime.TryParseExact(mt.Groups[1].Value + " " + mt.Groups[2].Value + mt.Groups[3].Value + mt.Groups[4].Value,
                                                         "yyyy-MM-dd HHmmss", Inv, DateTimeStyles.None, out dt)) s.Time = dt;
                bool verify = false;
                try
                {
                    foreach (string raw in File.ReadLines(f.FullName))
                    {
                        string l = Regex.Replace(raw, @"^\d\d:\d\d:\d\d ", "");
                        Match m = Regex.Match(l, @"Profile: (\w+) - ");
                        if (m.Success) s.Profile = m.Groups[1].Value.ToLower();
                        m = Regex.Match(l, @"Result: (PASS|FAIL)");
                        if (m.Success) s.Verdict = m.Groups[1].Value;
                        if (l.Contains("Dry run: nothing was changed")) s.Verdict = "DRY RUN";
                        if (l.Contains("Cancelled. Nothing was changed")) s.Verdict = "CANCELLED";
                        m = Regex.Match(l, @"^  PC adapter: (.+)$");
                        if (m.Success) s.Adapter = m.Groups[1].Value.Trim();
                        m = Regex.Match(l, @"^  PC      (?:now: |[^:]+: )(.+)$");
                        if (m.Success && !l.Contains("no change")) s.PcAddr = m.Groups[1].Value.Trim();
                        m = Regex.Match(l, @"^  Jetson  (?:now: |\S+ \([^)]*\): )(.+)$");
                        if (m.Success && !l.Contains("no change")) s.JetsonAddr = m.Groups[1].Value.Trim();
                        if (Regex.IsMatch(l, @"^\[\d/\d\] Verify")) { verify = true; continue; }
                        if (Regex.IsMatch(l, @"^\[\d/\d\] ")) verify = false;
                        if (!verify || l.Length < 8) continue;
                        // Add-Check: "  {result,-4}  {name,-18} {detail}"; Add-Note: the same with result and name empty.
                        m = Regex.Match(l, @"^  (PASS|FAIL|WARN|INFO|SKIP)  (.{18}) ?(.*)$");
                        if (m.Success) s.Checks.Add(new[] { m.Groups[1].Value, m.Groups[2].Value.Trim(), m.Groups[3].Value.Trim() });
                        else if (s.Checks.Count > 0 && l.StartsWith(new string(' ', 27)) && l.Trim().Length > 0)
                        {
                            var c = s.Checks[s.Checks.Count - 1];
                            c[2] = c[2] + "; " + l.Trim();
                        }
                    }
                }
                catch { }
                list.Add(s);
            }
            return list;
        }

        // ------------------------------------------------------------ iperf tests
        class Test
        {
            public string Name, Start = "", End = "", Profile = "", Status = "", Cmd = "", Final = "";
            public string Proto = "", Bw = "", Time = "", Parallel = "", Direction = "", Mode = "";
            public object Avg, Min, Max, LossPct, Lost, Total, Jitter, Retr;
            public List<object[]> Series = new List<object[]>();
            public string[] Lines = new string[0], ServerLines = new string[0];
        }

        static double? Dbl(object o)
        {
            if (o == null) return null;
            try { return Convert.ToDouble(o, Inv); } catch { return null; }
        }

        static object Round(double? v, int digits) { return v.HasValue ? (object)Math.Round(v.Value, digits) : null; }

        static Test ReadTest(string file)
        {
            var d = Json.ParseObject(File.ReadAllText(file, Encoding.UTF8));
            if (d == null) return null;
            var t = new Test { Name = Path.GetFileName(file) };
            t.Start = Json.Str(d, "start") ?? ""; t.End = Json.Str(d, "end") ?? "";
            t.Profile = Json.Str(d, "profile") ?? ""; t.Status = Json.Str(d, "status") ?? "";
            t.Cmd = Json.Str(d, "cmd") ?? ""; t.Final = Json.Str(d, "final") ?? "";
            var p = Json.Obj(Json.Get(d, "params"));
            t.Mode = Json.Str(p, "mode") ?? "client";
            t.Proto = Json.Str(p, "proto") ?? "";
            t.Bw = Json.Str(p, "bw") ?? ""; t.Time = Json.Str(p, "time") ?? ""; t.Parallel = Json.Str(p, "parallel") ?? "";
            t.Direction = t.Mode == "server" ? "Jetson = server" : Json.Bool(p, "reverse") ? "PC to Jetson" : "Jetson to PC";
            foreach (object o in Json.Arr(d, "series"))
            {
                var a = o as object[];
                if (a != null && a.Length >= 3) t.Series.Add(a);
            }
            t.Lines = Json.Arr(d, "lines").Select(x => Convert.ToString(x, Inv)).ToArray();
            t.ServerLines = Json.Arr(d, "serverLines").Select(x => Convert.ToString(x, Inv)).ToArray();

            // Average weighted by interval length, like the page.
            double dur = 0, sum = 0, mn = double.MaxValue, mx = double.MinValue;
            long lost = 0, total = 0; bool lossy = false; double? jit = null; long retr = 0; bool retrSeen = false;
            foreach (var a in t.Series)
            {
                double s0 = Dbl(a[0]) ?? 0, s1 = Dbl(a[1]) ?? 0, bw = Dbl(a[2]) ?? 0;
                double len = Math.Max(s1 - s0, 0);
                dur += len; sum += bw * len; mn = Math.Min(mn, bw); mx = Math.Max(mx, bw);
                if (a.Length > 3 && a[3] != null) { lossy = true; lost += (long)(Dbl(a[5]) ?? 0); total += (long)(Dbl(a[6]) ?? 0); }
                if (a.Length > 4 && a[4] != null) jit = Dbl(a[4]);
                if (a.Length > 7 && a[7] != null) { retrSeen = true; retr += (long)(Dbl(a[7]) ?? 0); }
            }
            if (t.Series.Count > 0)
            {
                t.Avg = Round(dur > 0 ? sum / dur : t.Series.Average(a => Dbl(a[2]) ?? 0), 3);
                t.Min = Round(mn, 3); t.Max = Round(mx, 3);
            }
            var stats = Json.Obj(Json.Get(d, "stats"));
            if (lossy) { t.Lost = lost; t.Total = total; t.LossPct = Round(total > 0 ? 100.0 * lost / total : 0, 3); }
            else
            {
                // UDP sender: the loss is known only from the receiver's final report ("0.12%  (3/2500)").
                Match m = Regex.Match(Json.Str(stats, "loss") ?? "", @"([\d.]+)%\s*\((\d+)/(\d+)\)");
                if (m.Success) { t.LossPct = Dbl(m.Groups[1].Value); t.Lost = long.Parse(m.Groups[2].Value); t.Total = long.Parse(m.Groups[3].Value); }
            }
            if (jit.HasValue) t.Jitter = Round(jit, 3);
            else
            {
                Match m = Regex.Match(Json.Str(stats, "jitter") ?? "", @"([\d.]+) ms");
                if (m.Success) t.Jitter = Dbl(m.Groups[1].Value);
            }
            if (retrSeen) t.Retr = retr;
            return t;
        }

        static List<Test> Tests()
        {
            var list = new List<Test>();
            if (!Directory.Exists(Recorder.Dir)) return list;
            foreach (var f in new DirectoryInfo(Recorder.Dir).GetFiles("iperf_*.json").OrderByDescending(x => x.Name))
            {
                try { var t = ReadTest(f.FullName); if (t != null) list.Add(t); } catch { }
            }
            return list;
        }

        // ------------------------------------------------------------ video sessions
        class Video
        {
            public string Name, Side = "", Started = "";
            public string[] Columns = new string[0];
            public List<string[]> Rows = new List<string[]>();
            public Dictionary<string, string> Summary = new Dictionary<string, string>();
            public bool Done { get { return Summary.ContainsKey("duration_s"); } }

            public int Col(string name) { return Array.IndexOf(Columns, name); }
            public object Sum(string col)
            {
                string s;
                if (Summary.TryGetValue(col == "lost" ? "lost" : col, out s)) return Cell(s);
                int i = Col(col);
                if (i < 0) return null;
                return Rows.Sum(r => i < r.Length ? (Dbl(Cell(r[i])) ?? 0) : 0);
            }
            public object AvgMbps
            {
                get
                {
                    string s;
                    if (Summary.TryGetValue("avg_mbps", out s)) return Cell(s);
                    int i = Math.Max(Col("in_mbps"), Col("out_mbps"));
                    if (i < 0 || Rows.Count == 0) return null;
                    return Math.Round(Rows.Average(r => i < r.Length ? (Dbl(Cell(r[i])) ?? 0) : 0), 3);
                }
            }
            public object Avg(string col)
            {
                int i = Col(col);
                if (i < 0) return null;
                var v = Rows.Select(r => i < r.Length ? Dbl(Cell(r[i])) : null).Where(x => x.HasValue).Select(x => x.Value).ToList();
                return v.Count == 0 ? null : (object)Math.Round(v.Average(), 2);
            }
            public object Max(string col)
            {
                int i = Col(col);
                if (i < 0) return null;
                var v = Rows.Select(r => i < r.Length ? Dbl(Cell(r[i])) : null).Where(x => x.HasValue).Select(x => x.Value).ToList();
                return v.Count == 0 ? null : (object)v.Max();
            }
        }

        // A CSV value: a number when it is one, else the text (null when empty).
        static object Cell(string s)
        {
            if (string.IsNullOrEmpty(s)) return null;
            double d;
            if (Regex.IsMatch(s, @"^-?\d+(\.\d+)?$") && double.TryParse(s, NumberStyles.Float, Inv, out d)) return d;
            return s;
        }

        static Video ReadVideo(string file)
        {
            var v = new Video { Name = Path.GetFileName(file) };
            bool header = false;
            using (var fs = new FileStream(file, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete))
            using (var sr = new StreamReader(fs, Encoding.UTF8))
            {
                string l;
                while ((l = sr.ReadLine()) != null)
                {
                    if (l.Length == 0) continue;
                    if (l.StartsWith("# "))
                    {
                        int c = l.IndexOf(',');
                        if (c < 0) continue;
                        string k = l.Substring(2, c - 2).Trim(), val = l.Substring(c + 1).Trim();
                        if (k == "side") v.Side = val;
                        else if (k == "started") v.Started = val;
                        else v.Summary[k] = val;
                        continue;
                    }
                    if (!header) { v.Columns = l.Split(','); header = true; continue; }
                    v.Rows.Add(l.Split(','));
                }
            }
            if (v.Side == "") v.Side = Regex.Match(v.Name, @"^(pc_rx|jetson_rx|jetson_tx)").Value;
            if (v.Started == "") v.Started = File.GetCreationTime(file).ToString("yyyy-MM-dd HH:mm:ss");
            return v;
        }

        static List<Video> Videos()
        {
            var list = new List<Video>();
            foreach (var pair in new[] { new[] { PcVideoDir, "pc_rx_*.csv" }, new[] { JetsonVideoDir, "jetson_*.csv" } })
            {
                if (!Directory.Exists(pair[0])) continue;
                foreach (var f in new DirectoryInfo(pair[0]).GetFiles(pair[1]).OrderByDescending(x => x.Name).Take(200))
                {
                    try { list.Add(ReadVideo(f.FullName)); } catch { }
                }
            }
            return list;
        }

        public static string SideText(string side)
        {
            switch (side)
            {
                case "pc_rx": return "PC receives";
                case "jetson_rx": return "Jetson receives";
                case "jetson_tx": return "Jetson sends";
                default: return side;
            }
        }

        // ------------------------------------------------------------ the Jetson's video files
        static DateTime lastFetch = DateTime.MinValue;
        static int fetching;
        public static string JetsonNote;   // why the Jetson's video files were not copied, or null

        // From History: in the background, at most every 30 s; the list refreshes when files arrived.
        public static void FetchJetsonSoon()
        {
            if ((DateTime.Now - lastFetch).TotalSeconds < 30) return;
            if (Interlocked.Exchange(ref fetching, 1) == 1) return;
            ThreadPool.QueueUserWorkItem(delegate
            {
                try
                {
                    if (FetchJetson() > 0)
                    {
                        var ev = new Dictionary<string, object>();
                        ev["type"] = "history";
                        Hub.Broadcast(ev);
                    }
                }
                catch (Exception e) { Log.Write("fetch jetson video: " + e.Message); }
                finally { Interlocked.Exchange(ref fetching, 0); }
            });
        }

        // Copies new (and unfinished) jetson_rx_/jetson_tx_ CSV files from ~/video_stream/logs. Returns how many.
        public static int FetchJetson()
        {
            lastFetch = DateTime.Now;
            string addr = Json.Str(Json.Obj(Json.Get(Monitor.Status, "links")), "sshAddr");
            if (string.IsNullOrEmpty(addr)) { JetsonNote = "the Jetson did not answer"; return 0; }
            string opts = "-o BatchMode=yes -o ConnectTimeout=5 -o LogLevel=ERROR -o StrictHostKeyChecking=accept-new -o HostName=" + addr;
            string output;
            int code = Run("ssh", "-n " + opts + " jetson \"cd video_stream/logs 2>/dev/null && ls -1 jetson_rx_*.csv jetson_tx_*.csv 2>/dev/null\"", 15000, out output);
            if (code == 255 || code < 0) { JetsonNote = "no SSH connection to the Jetson (" + addr + ")"; return 0; }
            Directory.CreateDirectory(JetsonVideoDir);
            var want = new List<string>();
            foreach (string n in output.Split('\n').Select(x => x.Trim()))
            {
                if (!Regex.IsMatch(n, @"^jetson_(rx|tx)_[0-9_-]+\.csv$")) continue;
                string local = Path.Combine(JetsonVideoDir, n);
                if (!File.Exists(local) || !File.ReadAllText(local).Contains("# duration_s,")) want.Add(n);
            }
            int got = 0;
            for (int i = 0; i < want.Count; i += 40)
            {
                var part = want.Skip(i).Take(40).ToList();
                string src = string.Join(" ", part.Select(n => "jetson:video_stream/logs/" + n));
                code = Run("scp", "-q " + opts + " " + src + " \"" + JetsonVideoDir + "\"", 60000, out output);
                if (code == 0) got += part.Count;
                else { JetsonNote = "copying the Jetson's video files failed (scp exit " + code + ")"; return got; }
            }
            JetsonNote = null;
            if (got > 0) Log.Write("copied " + got + " video files from the Jetson (" + addr + ")");
            return got;
        }

        static int Run(string file, string args, int timeout, out string output)
        {
            output = "";
            try
            {
                var psi = new ProcessStartInfo(file, args);
                psi.UseShellExecute = false; psi.CreateNoWindow = true;
                psi.RedirectStandardOutput = true; psi.RedirectStandardError = true; psi.RedirectStandardInput = true;
                psi.StandardOutputEncoding = Encoding.UTF8;
                using (var p = Process.Start(psi))
                {
                    p.StandardInput.Close();
                    var err = p.StandardError.ReadToEndAsync();
                    var outTask = p.StandardOutput.ReadToEndAsync();
                    if (!p.WaitForExit(timeout)) { try { p.Kill(); } catch { } return -1; }
                    output = outTask.Result;
                    return p.ExitCode;
                }
            }
            catch { return -1; }
        }

        // ------------------------------------------------------------ text (viewer and .txt)
        public static string Text(string name)
        {
            string f = Resolve(name);
            if (f == null) return null;
            switch (Kind(name))
            {
                case "setup": return File.ReadAllText(f, Encoding.UTF8);
                case "iperf": return TestText(ReadTest(f));
                default: return VideoText(ReadVideo(f));
            }
        }

        static string F(object v)
        {
            if (v == null) return "-";
            if (v is double || v is float || v is decimal) return Convert.ToDouble(v, Inv).ToString("0.###", Inv);
            return Convert.ToString(v, Inv);
        }

        static string TestText(Test t)
        {
            var sb = new StringBuilder();
            sb.AppendLine("iperf test   " + t.Start + "  ->  " + t.End + (t.Status == "done" ? "" : "   (" + t.Status + ")"));
            sb.AppendLine("Profile:     " + t.Profile.ToUpper());
            sb.AppendLine("Command:     " + t.Cmd);
            sb.AppendLine("Test:        " + t.Proto + "   " + t.Direction + (t.Bw != "" ? "   -b " + t.Bw : "") + (t.Time != "" ? "   -t " + t.Time : "") +
                          (t.Parallel != "" && t.Parallel != "1" ? "   -P " + t.Parallel : ""));
            sb.AppendLine("Mb/s:        average " + F(t.Avg) + "   min " + F(t.Min) + "   max " + F(t.Max));
            sb.AppendLine("Loss:        " + (t.LossPct == null ? "-" : F(t.LossPct) + "%  (" + F(t.Lost) + "/" + F(t.Total) + ")") +
                          "   jitter " + (t.Jitter == null ? "-" : F(t.Jitter) + " ms") + "   retransmits " + F(t.Retr));
            if (t.Final != "") sb.AppendLine("Final:       " + t.Final.Replace("   ·   ", "   "));
            sb.AppendLine();
            sb.AppendLine("Intervals");
            sb.AppendLine(string.Format(Inv, "  {0,8} {1,8} {2,10} {3,8} {4,10} {5,14} {6,6}", "start s", "end s", "Mb/s", "loss %", "jitter ms", "lost/total", "retr"));
            foreach (var a in t.Series)
            {
                Func<int, object> at = i => i < a.Length ? a[i] : null;
                sb.AppendLine(string.Format(Inv, "  {0,8} {1,8} {2,10} {3,8} {4,10} {5,14} {6,6}", F(at(0)), F(at(1)), F(at(2)),
                              at(3) == null ? "-" : F(Round(Dbl(at(3)), 3)), at(4) == null ? "-" : F(Round(Dbl(at(4)), 3)),
                              at(3) == null ? "-" : F(at(5)) + "/" + F(at(6)), F(at(7))));
            }
            sb.AppendLine();
            sb.AppendLine("Log (iperf_web on the Jetson)");
            foreach (string l in t.Lines) sb.AppendLine("  " + l);
            if (t.ServerLines.Length > 0)
            {
                sb.AppendLine();
                sb.AppendLine("iperf3 server on this PC");
                foreach (string l in t.ServerLines) sb.AppendLine("  " + l);
            }
            return sb.ToString();
        }

        static string VideoText(Video v)
        {
            var sb = new StringBuilder();
            sb.AppendLine("Video session   " + SideText(v.Side) + "   started " + v.Started + (v.Done ? "" : "   (not finished, or stopped without a summary)"));
            sb.AppendLine();
            if (v.Summary.Count > 0)
            {
                sb.AppendLine("Summary");
                foreach (var kv in v.Summary) sb.AppendLine(string.Format(Inv, "  {0,-16} {1}", kv.Key, kv.Value));
                sb.AppendLine();
            }
            sb.AppendLine("Per second");
            var width = v.Columns.Select(c => Math.Max(c.Length, 6)).ToArray();
            sb.AppendLine("  " + string.Join("  ", v.Columns.Select((c, i) => c.PadLeft(width[i]))));
            foreach (var r in v.Rows)
                sb.AppendLine("  " + string.Join("  ", r.Select((c, i) => c.PadLeft(i < width.Length ? width[i] : 6))));
            return sb.ToString();
        }

        // ------------------------------------------------------------ the workbook
        // labels: the app's words in its language (English when missing).
        static List<XlsxSheet> Workbook(Func<string, string> L)
        {
            var setups = Setups(1000);
            var tests = Tests();
            var videos = Videos();

            var sum = new XlsxSheet(L("Summary"), L("Time"), L("Kind"), L("Profile"), L("Result"), L("Details"), L("File"));
            var net = new XlsxSheet(L("Network setups"), L("Time"), L("Profile"), L("Result"), L("PC adapter"), L("PC addresses"), L("Jetson addresses"), L("Checks"), L("File"));
            var chk = new XlsxSheet(L("Checks"), L("Setup time"), L("Profile"), L("Check"), L("Result"), L("Detail"));
            var tst = new XlsxSheet(L("iperf tests"), L("Start"), L("End"), L("Profile"), L("Protocol"), L("Direction"), L("Bitrate (-b)"), L("Duration (-t)"),
                                    L("Streams (-P)"), L("Average Mb/s"), L("Min Mb/s"), L("Max Mb/s"), L("Loss %"), L("Lost"), L("Total"), L("Jitter ms"),
                                    L("Retransmits"), L("Intervals"), L("Status"), L("Final"), L("Command"), L("File"));
            var itv = new XlsxSheet(L("iperf intervals"), L("Test start"), L("Protocol"), L("Start s"), L("End s"), L("Mb/s"), L("Loss %"), L("Jitter ms"), L("Lost"), L("Total"), L("Retransmits"));
            var vid = new XlsxSheet(L("Video sessions"), L("Start"), L("Side"), L("Seconds"), L("Average Mb/s"), L("Average fps"), L("Lost"), L("Lost %"), L("Out of order"),
                                    L("Keyframes"), L("Frames"), L("Average CPU %"), L("Max temperature °C"), L("Finished"), L("File"),
                                    L("Average jitter ms"), L("Average end-to-end delay ms"), L("Max end-to-end delay ms"), L("Freezes"), L("Freeze ms"), L("Decode errors"), L("Damaged packets"), L("Video file"), L("Sent as"));
            string[] secCols = { "time", "in_mbps", "out_mbps", "pkt_s", "lost", "reorder", "fps", "keyframes", "dec_drop", "nic_fifo", "sock_drop", "udp_buf_err",
                                 "eth_rx_mbps", "eth_tx_mbps", "tx_drop", "loops", "cpu_pct", "temp_c", "video",
                                 "shown_fps", "jitter_ms", "net_ms", "delay_ms", "delay_max_ms", "freezes", "freeze_ms", "dec_err", "damaged", "other_stream" };
            string[] secNames = { "Time", "In Mb/s", "Out Mb/s", "Packets/s", "Lost", "Out of order", "fps", "Keyframes", "Decoder drops", "NIC FIFO drops", "Socket drops",
                                  "UDP buffer errors", "Ethernet in Mb/s", "Ethernet out Mb/s", "Send drops", "File loops", "CPU %", "Temperature °C", "Video window",
                                  "Frames shown", "Jitter ms", "Network delay ms", "End-to-end delay ms", "Max end-to-end delay ms", "Freezes", "Freeze ms", "Decode errors", "Damaged packets", "Other stream packets" };
            var sec = new XlsxSheet(L("Video seconds"), new[] { L("Session start"), L("Side") }.Concat(secNames.Select(L)).ToArray());

            foreach (var s in setups)
            {
                string time = s.Time.ToString("yyyy-MM-dd HH:mm:ss");
                int pass = s.Checks.Count(c => c[0] == "PASS"), fail = s.Checks.Count(c => c[0] == "FAIL"), warn = s.Checks.Count(c => c[0] == "WARN");
                string checks = s.Checks.Count == 0 ? "" : pass + " PASS, " + fail + " FAIL, " + warn + " WARN";
                sum.Add(time, L("Network setup"), s.Profile.ToUpper(), s.Verdict, checks, s.Name);
                net.Add(time, s.Profile.ToUpper(), s.Verdict, s.Adapter, s.PcAddr, s.JetsonAddr, checks, s.Name);
                foreach (var c in s.Checks) chk.Add(time, s.Profile.ToUpper(), c[1], c[0], c[2]);
            }
            foreach (var t in tests)
            {
                string details = t.Proto + " " + L(t.Direction) + (t.Bw != "" ? " -b " + t.Bw : "") + " · " + L("average") + " " + F(t.Avg) + " Mb/s" +
                                 (t.LossPct != null ? " · " + L("loss") + " " + F(t.LossPct) + "%" : "");
                sum.Add(t.Start, L("iperf test"), t.Profile.ToUpper(), L(t.Status), details, t.Name);
                tst.Add(t.Start, t.End, t.Profile.ToUpper(), t.Proto, L(t.Direction), t.Bw, Cell(t.Time), Cell(t.Parallel), t.Avg, t.Min, t.Max,
                        t.LossPct, t.Lost, t.Total, t.Jitter, t.Retr, t.Series.Count, L(t.Status), t.Final.Replace("   ·   ", "; "), t.Cmd, t.Name);
                foreach (var a in t.Series)
                {
                    Func<int, object> at = i => i < a.Length ? a[i] : null;
                    itv.Add(t.Start, t.Proto, Dbl(at(0)), Dbl(at(1)), Dbl(at(2)), Round(Dbl(at(3)), 4), Round(Dbl(at(4)), 4), Dbl(at(5)), Dbl(at(6)), Dbl(at(7)));
                }
            }
            foreach (var v in videos)
            {
                object lostPct = v.Summary.ContainsKey("lost_pct") ? Cell(v.Summary["lost_pct"]) : null;
                object avgFps = v.Summary.ContainsKey("avg_fps") ? Cell(v.Summary["avg_fps"]) : v.Avg("fps");
                object seconds = v.Summary.ContainsKey("duration_s") ? Cell(v.Summary["duration_s"]) : (object)v.Rows.Count;
                object keys = v.Summary.ContainsKey("keyframes") ? Cell(v.Summary["keyframes"]) : v.Sum("keyframes");
                object frames = v.Summary.ContainsKey("frames") ? Cell(v.Summary["frames"]) : null;
                object reorder = v.Summary.ContainsKey("reordered") ? Cell(v.Summary["reordered"]) : v.Sum("reorder");
                object lost = v.Col("lost") >= 0 || v.Summary.ContainsKey("lost") ? v.Sum("lost") : null;
                sum.Add(v.Started, L("Video session"), "", v.Done ? L("done") : L("not finished"),
                        L(SideText(v.Side)) + " · " + F(v.AvgMbps) + " Mb/s" + (lost != null ? " · " + L("lost") + " " + F(lost) : ""), v.Name);
                Func<string, object> S = k => v.Summary.ContainsKey(k) ? Cell(v.Summary[k]) : null;
                string sentAs = !v.Summary.ContainsKey("mode") ? null : v.Summary["mode"] != "encode" ? "as is" :
                                string.Join(" ", new[] { "codec", "bitrate", "size", "frame_rate" }.Where(k => v.Summary.ContainsKey(k)).Select(k => v.Summary[k]));
                vid.Add(v.Started, L(SideText(v.Side)), seconds, v.AvgMbps, avgFps, lost, lostPct, reorder, keys, frames,
                        v.Avg("cpu_pct"), v.Max("temp_c"), v.Done ? L("yes") : L("no"), v.Name,
                        S("avg_jitter_ms"), S("avg_end_to_end_ms"), S("max_end_to_end_ms"), S("freezes"), S("freeze_ms"), S("decode_errors"), S("damaged"), S("file"), sentAs);
                foreach (var r in v.Rows)
                {
                    var row = new List<object> { v.Started, L(SideText(v.Side)) };
                    foreach (string c in secCols)
                    {
                        int i = v.Col(c);
                        row.Add(i >= 0 && i < r.Length ? (c == "time" || c == "video" ? (object)r[i] : Cell(r[i])) : null);
                    }
                    sec.Add(row.ToArray());
                }
            }
            sum.Rows.Sort((a, b) => string.CompareOrdinal(Convert.ToString(b[0]), Convert.ToString(a[0])));
            if (JetsonNote != null) sum.Add("", L("Note"), "", "", L("The Jetson's video sessions are missing") + ": " + JetsonNote, "");
            return new List<XlsxSheet> { sum, net, chk, tst, itv, vid, sec };
        }

        // ------------------------------------------------------------ export
        // Returns the file written, or null when the Save As window was cancelled. Throws on errors.
        public static string Run(Dictionary<string, object> b)
        {
            string kind = Json.Str(b, "kind") ?? "";
            var labels = Json.Obj(Json.Get(b, "labels")) ?? new Dictionary<string, object>();
            Func<string, string> L = s => { string v = Json.Str(labels, s); return string.IsNullOrEmpty(v) ? s : v; };
            string stamp = DateTime.Now.ToString("yyyy-MM-dd_HHmm");
            string path;
            if (kind == "txt")
            {
                string name = Json.Str(b, "name") ?? "";
                string text = Text(name);
                if (text == null) throw new ArgumentException("No such run: " + name);
                path = AskPath(Path.GetFileNameWithoutExtension(name) + ".txt", "Text (*.txt)|*.txt");
                if (path == null) return null;
                File.WriteAllText(path, text.Replace("\r\n", "\n").Replace("\n", "\r\n"), new UTF8Encoding(true));
            }
            else if (kind == "xlsx")
            {
                FetchJetson();
                bool rtl = Json.Str(b, "lang") == "he";
                var sheets = Workbook(L);
                path = AskPath("TrafficGenerator_history_" + stamp + ".xlsx", "Excel (*.xlsx)|*.xlsx");
                if (path == null) return null;
                Xlsx.Write(path, sheets, rtl);
            }
            else throw new ArgumentException("kind must be txt or xlsx");
            lock (exported) exported.Add(path);
            Log.Write("exported " + path);
            return path;
        }

        public static bool WasExported(string path) { lock (exported) return path != null && exported.Contains(path); }

        static string AskPath(string fileName, string filter)
        {
            if (TestPath != null) { Directory.CreateDirectory(TestPath); return Path.Combine(TestPath, fileName); }
            string result = null;
            Exception error = null;
            var t = new Thread(delegate ()
            {
                try
                {
                    // A hidden, top-most owner: the window comes up in front of the app's window.
                    using (var owner = new Form())
                    using (var dlg = new SaveFileDialog())
                    {
                        owner.TopMost = true; owner.ShowInTaskbar = false; owner.Opacity = 0;
                        owner.FormBorderStyle = FormBorderStyle.None; owner.StartPosition = FormStartPosition.CenterScreen;
                        owner.Show(); owner.Activate();
                        dlg.FileName = fileName; dlg.Filter = filter; dlg.AddExtension = true; dlg.OverwritePrompt = true;
                        string downloads = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), "Downloads");
                        dlg.InitialDirectory = Directory.Exists(downloads) ? downloads : Environment.GetFolderPath(Environment.SpecialFolder.MyDocuments);
                        if (dlg.ShowDialog(owner) == DialogResult.OK) result = dlg.FileName;
                    }
                }
                catch (Exception e) { error = e; }
            });
            t.SetApartmentState(ApartmentState.STA);
            t.IsBackground = true;
            t.Start();
            t.Join();
            if (error != null) throw error;
            return result;
        }
    }
}
