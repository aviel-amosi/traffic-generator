// Records every iperf test the Jetson's page (iperf_web) runs, while the app is open: it follows the
// page's own GET /api/state (older iperf_web versions have it too) and, when a test ends, writes one
// JSON file to %LOCALAPPDATA%\TrafficGenerator\history\iperf_<time>_<epoch>-<run>.json.
// Nothing changes on the Jetson.
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Net;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;

namespace TrafficGenerator
{
    static class Recorder
    {
        public const int Keep = 200;
        public static string Dir { get { return Path.Combine(App.DataDir, "history"); } }
        public static string Override;   // --record-url (tests): follow this page instead of the monitor's

        // The run being followed
        static string url, epoch;
        static int next;
        static readonly List<object[]> lines = new List<object[]>();      // [seq, text, tag] of the page's log
        static readonly SortedDictionary<double, object[]> series = new SortedDictionary<double, object[]>();
        static int runId = -1;
        static bool active;
        static DateTime startedAt, lastSeen;
        static int serverFrom;
        static Dictionary<string, object> last;

        public static void Start()
        {
            Directory.CreateDirectory(Dir);
            var t = new Thread(Loop);
            t.IsBackground = true;
            t.Name = "recorder";
            t.Start();
        }

        static void Loop()
        {
            while (true)
            {
                try { Poll(); } catch (Exception e) { Log.Write("recorder: " + e.Message); }
                Thread.Sleep(2000);
            }
        }

        static string PageUrl()
        {
            if (!string.IsNullOrEmpty(Override)) return Override.TrimEnd('/');
            var links = Json.Obj(Json.Get(Monitor.Status, "links"));
            string u = Json.Str(links, "webUrl");
            return string.IsNullOrEmpty(u) ? null : u.TrimEnd('/');
        }

        static Dictionary<string, object> Get(string u)
        {
            var rq = (HttpWebRequest)WebRequest.Create(u);
            rq.Timeout = 4000;
            rq.ReadWriteTimeout = 4000;
            rq.Proxy = null;
            using (var r = (HttpWebResponse)rq.GetResponse())
            using (var sr = new StreamReader(r.GetResponseStream(), Encoding.UTF8))
                return Json.ParseObject(sr.ReadToEnd());
        }

        static void Poll()
        {
            string u = PageUrl();
            if (u != url && u != null)
            {
                // Another page (e.g. the profile changed): start over; a test in progress is saved as it was.
                if (active && url != null) Save("interrupted");
                url = u; epoch = null; next = 0; lines.Clear(); runId = -1;
            }
            if (url == null) return;
            if (u == null)
            {
                if (active && (DateTime.Now - lastSeen).TotalSeconds > 60) Save("interrupted");
                return;
            }

            Dictionary<string, object> st;
            try { st = Get(url + "/api/state?since=" + next + "&epoch=" + Uri.EscapeDataString(epoch ?? "")); }
            catch
            {
                if (active && (DateTime.Now - lastSeen).TotalSeconds > 60) Save("interrupted");
                return;
            }
            if (st == null) return;
            lastSeen = DateTime.Now;

            string ep = Json.Str(st, "epoch") ?? "";
            if (ep != epoch)
            {
                // iperf_web restarted: its log starts again.
                if (active) Save("interrupted");
                epoch = ep; lines.Clear(); runId = -1;
            }
            foreach (object o in Json.Arr(st, "lines"))
            {
                var l = o as object[] ?? (o is System.Collections.ArrayList ? ((System.Collections.ArrayList)o).ToArray() : null);
                if (l != null && l.Length >= 2) lines.Add(l);
            }
            if (lines.Count > 5000) lines.RemoveRange(0, lines.Count - 5000);
            next = Json.Int(st, "next", next);

            int rid = Json.Int(st, "run_id", 0);
            string status = Json.Str(st, "status") ?? "idle";
            bool running = status != "idle";

            if (active && rid != runId) Save("done");          // a new test began before an idle poll was seen
            if (rid != runId && rid > 0)
            {
                runId = rid;
                series.Clear();
                if (running)
                {
                    active = true;
                    startedAt = HeaderTime() ?? DateTime.Now;
                    serverFrom = IperfServer.Total;
                }
                else if (!Saved(rid))
                {
                    // A test that ended while the app was closed (or before this poll): saved from what the page still has.
                    active = true;
                    startedAt = HeaderTime() ?? DateTime.Now;
                    serverFrom = IperfServer.Total;
                }
            }
            if (!active) return;
            foreach (object o in Json.Arr(st, "series"))
            {
                var p = o as object[] ?? (o is System.Collections.ArrayList ? ((System.Collections.ArrayList)o).ToArray() : null);
                if (p != null && p.Length >= 3) series[Num(p[0])] = p;
            }
            last = st;
            if (!running) Save("done");
        }

        static bool Saved(int rid)
        {
            try { return Directory.GetFiles(Dir, "iperf_*_" + epoch + "-" + rid + ".json").Length > 0; } catch { return false; }
        }

        static double Num(object o)
        {
            try { return Convert.ToDouble(o, CultureInfo.InvariantCulture); } catch { return 0; }
        }

        // This run's lines: from its "=== <date> <time>  <command>" header to the end.
        static List<object[]> RunLines()
        {
            int from = 0;
            for (int i = lines.Count - 1; i >= 0; i--)
            {
                string t = Convert.ToString(lines[i][1]);
                if (t.StartsWith("=== ") && !t.StartsWith("=== iperf3 exited")) { from = i; break; }
            }
            return lines.Skip(from).ToList();
        }

        static DateTime? HeaderTime()
        {
            foreach (var l in RunLines())
            {
                Match m = Regex.Match(Convert.ToString(l[1]), @"^=== (\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)");
                DateTime d;
                if (m.Success && DateTime.TryParseExact(m.Groups[1].Value, "yyyy-MM-dd HH:mm:ss", CultureInfo.InvariantCulture, DateTimeStyles.None, out d)) return d;
            }
            return null;
        }

        static void Save(string how)
        {
            active = false;
            if (last == null || series.Count == 0 && RunLines().Count < 2) return;
            try
            {
                var d = new Dictionary<string, object>();
                d["kind"] = "iperf";
                d["key"] = epoch + "-" + runId;
                d["status"] = how;
                d["start"] = startedAt.ToString("yyyy-MM-dd HH:mm:ss");
                d["end"] = DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss");
                d["profile"] = Json.Str(Profiles.LastRun(), "profile") ?? "";
                d["page"] = url;
                d["cmd"] = Json.Str(last, "cmd") ?? "";
                d["params"] = Json.Get(last, "run_params");
                d["series"] = series.Values.ToArray();
                d["stats"] = Json.Get(last, "stats");
                d["final"] = Json.Str(last, "final") ?? "";
                d["lines"] = RunLines().Select(l => Convert.ToString(l[1])).ToArray();
                d["serverLines"] = IperfServer.LinesSince(serverFrom);
                string name = "iperf_" + startedAt.ToString("yyyy-MM-dd_HHmmss") + "_" + Regex.Replace(epoch + "-" + runId, @"[^A-Za-z0-9-]", "") + ".json";
                File.WriteAllText(Path.Combine(Dir, name), Json.Serialize(d), new UTF8Encoding(false));
                Log.Write("recorded iperf test " + name + " (" + how + ", " + series.Count + " intervals)");
                foreach (var old in new DirectoryInfo(Dir).GetFiles("iperf_*.json").OrderByDescending(f => f.Name).Skip(Keep)) old.Delete();
                var ev = new Dictionary<string, object>();
                ev["type"] = "history";
                ev["name"] = name;
                Hub.Broadcast(ev);
            }
            catch (Exception e) { Log.Write("recorder save: " + e.Message); }
            finally { series.Clear(); }
        }
    }
}
