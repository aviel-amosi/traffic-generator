// Video: the Jetson sends a file to this PC (video_tx.py --events, RTP/MPEG-TS over UDP), and the
// window shows it next to the original with live metrics.
//
//   Jetson video_tx.py --RTP--> UDP port (5004) --> counted here, put back in order --> 127.0.0.1 -->
//   ffmpeg (decodes, MJPEG to its stdout) --> /api/video/stream --> the <img> in the window
//
// What is measured, once a second (the "video" events, and logs\pc_rx_<time>.csv for History):
//   - RTP: received / lost / out of order / late / duplicate packets, as pc_video_rx.py counts them
//   - frames and keyframes that arrived (from the MPEG-TS), frames shown (out of ffmpeg)
//   - jitter: RFC 3550's formula on the arrival of the frames, against their timestamps
//   - delay: for a frame, the moment it was shown here minus the moment the Jetson sent it. The two
//     clocks differ, so the difference is measured over the SSH session ("t" -> "clock", the answer
//     with the shortest round trip wins). "net" is the same up to the frame's arrival here.
//   - freezes: the picture stood still for more than 3 frame times (at least 200 ms)
// The sender runs over SSH with its stdin open: "q" stops it, and so does the end of this app.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Net;
using System.Net.NetworkInformation;
using System.Net.Sockets;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;

namespace TrafficGenerator
{
    // Loss / reorder / duplicate accounting from the 16-bit RTP sequence numbers (RtpSeqStats in
    // video_rx.py): a gap opens "missing" entries; one that arrives later is out of order (late when it
    // came after the jitter buffer's time), one still missing after "expire" seconds is lost.
    class RtpStats
    {
        readonly double jitter, expire;
        int highest = -1;
        readonly Dictionary<int, double> missing = new Dictionary<int, double>();
        public long Received, Lost, Reordered, Late, Duplicates, Restarts, NotRtp;
        public double MaxDelay;

        public RtpStats(double jitterSeconds)
        {
            jitter = jitterSeconds;
            expire = Math.Max(0.5, jitterSeconds + 0.1);
        }

        public double Expire { get { return expire; } }

        // false: not an RTP packet
        public bool Feed(byte[] d, int len, double now)
        {
            if (len < 12 || (d[0] >> 6) != 2) { NotRtp++; return false; }
            int seq = (d[2] << 8) | d[3];
            Received++;
            if (highest < 0) { highest = seq; return true; }
            int diff = (seq - highest) & 0xFFFF;
            if (diff == 0) Duplicates++;
            else if (diff < 0x8000)
            {
                if (diff > 3000) { Restarts++; missing.Clear(); }            // the sender started over
                else for (int k = 1; k < diff; k++) missing[(highest + k) & 0xFFFF] = now;
                highest = seq;
            }
            else
            {
                double seen;
                if (missing.TryGetValue(seq, out seen))
                {
                    missing.Remove(seq);
                    double delay = now - seen;
                    Reordered++;
                    if (delay > MaxDelay) MaxDelay = delay;
                    if (delay > jitter) Late++;
                }
                else if (0x10000 - diff > 3000) { Restarts++; missing.Clear(); highest = seq; }
                else Duplicates++;
            }
            return true;
        }

        public void ExpireOld(double now)
        {
            if (missing.Count == 0) return;
            var old = missing.Where(kv => now - kv.Value > expire).Select(kv => kv.Key).ToList();
            foreach (int s in old) missing.Remove(s);
            Lost += old.Count;
        }
    }

    // The jitter buffer: every packet is handed on "delay" seconds after it arrived, in sequence order.
    // A packet that comes out of order within that time takes its place; one that comes later than
    // the packets after it were handed on is dropped (it is "late"). A lost packet costs no waiting:
    // the picture is behind by a constant time, as in a player, and does not stop for every gap.
    class PlayoutBuffer
    {
        struct Held { public byte[] Data; public double Due; }

        readonly double delay;
        readonly Action<byte[], int> send;
        readonly SortedDictionary<long, Held> held = new SortedDictionary<long, Held>();
        long next = -1, highest = -1;

        public PlayoutBuffer(double delaySeconds, Action<byte[], int> send)
        {
            delay = delaySeconds;
            this.send = send;
        }

        public void Add(byte[] d, int len, double now)
        {
            int seq = (d[2] << 8) | d[3];
            long ext;
            if (highest < 0) { ext = seq; highest = ext; next = ext; }
            else
            {
                ext = (highest & ~0xFFFFL) + seq;
                if (ext - highest > 0x8000) ext -= 0x10000;
                else if (highest - ext > 0x8000) ext += 0x10000;
                if (ext - highest > 3000 || next - ext > 3000 || held.Count > 20000)      // the sender started over
                {
                    foreach (var kv in held) send(kv.Value.Data, kv.Value.Data.Length);
                    held.Clear();
                    next = ext;
                    highest = ext;
                }
                if (ext > highest) highest = ext;
            }
            if (ext < next || held.ContainsKey(ext)) return;                  // too late, or a duplicate
            var copy = new byte[len];
            Buffer.BlockCopy(d, 0, copy, 0, len);
            held[ext] = new Held { Data = copy, Due = now + delay };
            Release(now);
        }

        // Hands on what is due. Returns the seconds until the next packet is (1 when none waits).
        public double Release(double now)
        {
            while (held.Count > 0)
            {
                KeyValuePair<long, Held> first = default(KeyValuePair<long, Held>);
                foreach (var kv in held) { first = kv; break; }
                if (first.Value.Due > now) return first.Value.Due - now;
                send(first.Value.Data, first.Value.Data.Length);
                held.Remove(first.Key);
                next = first.Key + 1;
            }
            return 1;
        }
    }

    // What the RTP sequence numbers cannot show: that a packet which arrived is whole. Each RTP packet
    // carries whole MPEG-TS packets of 188 bytes, each starting with 0x47 and with a 4-bit counter per
    // stream that goes up by one. A packet cut short, or with TS packets missing, changed or out of
    // place inside it, is "damaged". Changed bytes inside the picture data itself are not seen here
    // (only the decoder notices those). Fed in sequence order, after the jitter buffer; a gap in the
    // RTP numbers starts the counters over, since a lost RTP packet is already counted as lost.
    class TsCheck
    {
        readonly int[] cc = new int[8192];
        int lastSeq = -1;
        public long Damaged, BadSize, BadSync, CcErrors;

        public TsCheck() { Reset(); }

        void Reset() { for (int i = 0; i < cc.Length; i++) cc[i] = -1; }

        public void Feed(byte[] d, int len)
        {
            if (len < 12) return;
            int seq = (d[2] << 8) | d[3];
            if (lastSeq >= 0 && seq != ((lastSeq + 1) & 0xFFFF)) Reset();
            lastSeq = seq;
            int off = 12 + 4 * (d[0] & 0x0F);
            if ((d[0] & 0x10) != 0 && len >= off + 4) off += 4 + 4 * ((d[off + 2] << 8) | d[off + 3]);
            bool bad = false;
            if (len <= off || (len - off) % 188 != 0) { BadSize++; bad = true; }
            for (int p = off; p + 188 <= len; p += 188)
            {
                if (d[p] != 0x47) { BadSync++; bad = true; Reset(); continue; }    // the counters start over after it
                int pid = ((d[p + 1] & 0x1F) << 8) | d[p + 2];
                int afc = (d[p + 3] >> 4) & 3, c = d[p + 3] & 0x0F;
                if (pid == 0x1FFF || (afc & 1) == 0) continue;          // padding, or no payload: the counter does not move
                bool discontinuity = (afc & 2) != 0 && d[p + 4] > 0 && (d[p + 5] & 0x80) != 0;
                int prev = cc[pid];
                if (prev >= 0 && !discontinuity && c != ((prev + 1) & 15) && c != prev) { CcErrors++; bad = true; }
                cc[pid] = c;
            }
            if (len <= off || (len - off) % 188 != 0) Reset();   // its last TS packet is gone: the next RTP packet starts the counters over
            if (bad) Damaged++;
        }
    }

    // Lines and exact byte counts from one stream (ffmpeg's "mpjpeg" output).
    class ByteReader
    {
        readonly Stream s;
        readonly byte[] buf = new byte[64 * 1024];
        int pos, end;

        public ByteReader(Stream s) { this.s = s; }

        bool Fill()
        {
            pos = 0;
            end = s.Read(buf, 0, buf.Length);
            return end > 0;
        }

        // null at the end of the stream
        public string ReadLine()
        {
            var sb = new StringBuilder();
            while (true)
            {
                if (pos >= end && !Fill()) return sb.Length > 0 ? sb.ToString() : null;
                byte b = buf[pos++];
                if (b == (byte)'\n') return sb.ToString().TrimEnd('\r');
                if (sb.Length < 4096) sb.Append((char)b);
            }
        }

        public byte[] ReadExact(int n)
        {
            var data = new byte[n];
            int have = 0;
            while (have < n)
            {
                if (pos >= end && !Fill()) return null;
                int take = Math.Min(n - have, end - pos);
                Buffer.BlockCopy(buf, pos, data, have, take);
                pos += take;
                have += take;
            }
            return data;
        }
    }

    static class Video
    {
        public static string SenderOverride;     // --video-sender CMD (tests): run this instead of the Jetson's sender over SSH
        static readonly CultureInfo Inv = CultureInfo.InvariantCulture;
        const int KeepRows = 120;

        public static string FilesDir { get { return Path.Combine(App.Root, @"video_stream\video_file_running"); } }
        static string LogDir { get { return Path.Combine(App.Root, @"video_stream\windows\logs"); } }
        static readonly string[] Extensions = { ".mp4", ".m4v", ".mov", ".mkv", ".webm", ".ts", ".avi" };

        // ------------------------------------------------------------ this PC's clock, in seconds
        static readonly Stopwatch watch = Stopwatch.StartNew();
        static readonly double epoch = (DateTime.UtcNow - new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc)).TotalSeconds;
        static double Now() { return epoch + watch.Elapsed.TotalSeconds; }

        // ------------------------------------------------------------ ffmpeg, ffprobe
        static readonly Dictionary<string, string> tools = new Dictionary<string, string>();

        // The full path of ffmpeg.exe / ffprobe.exe, or null: tools\ffmpeg in this folder (no internet needed),
        // then PATH, then where winget puts Gyan.FFmpeg.
        public static string Tool(string name)
        {
            lock (tools)
            {
                string hit;
                if (tools.TryGetValue(name, out hit) && File.Exists(hit)) return hit;
                string exe = name + ".exe";
                var dirs = new List<string>();
                if (App.Root != null) dirs.Add(Path.Combine(App.Root, @"tools\ffmpeg"));
                foreach (string d in (Environment.GetEnvironmentVariable("PATH") ?? "").Split(';')) if (d.Trim() != "") dirs.Add(d.Trim());
                string local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
                dirs.Add(Path.Combine(local, @"Microsoft\WinGet\Links"));
                foreach (string d in dirs)
                {
                    try { string f = Path.Combine(d, exe); if (File.Exists(f)) { tools[name] = f; return f; } } catch { }
                }
                try
                {
                    string packages = Path.Combine(local, @"Microsoft\WinGet\Packages");
                    if (Directory.Exists(packages))
                        foreach (string d in Directory.GetDirectories(packages, "Gyan.FFmpeg*"))
                        {
                            string f = Directory.GetFiles(d, exe, SearchOption.AllDirectories).FirstOrDefault();
                            if (f != null) { tools[name] = f; return f; }
                        }
                }
                catch { }
                return null;
            }
        }

        // Runs a short command and returns its exit code (-1: could not run, or too slow) and output.
        internal static int Exec(string file, string args, int timeoutMs, out string output, Action<Process> started)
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
                    if (started != null) started(p);
                    p.StandardInput.Close();
                    var err = p.StandardError.ReadToEndAsync();
                    var outTask = p.StandardOutput.ReadToEndAsync();
                    if (!p.WaitForExit(timeoutMs)) { try { p.Kill(); } catch { } return -1; }
                    output = outTask.Result;
                    return p.ExitCode;
                }
            }
            catch { return -1; }
        }

        // ------------------------------------------------------------ the files to send
        static readonly Dictionary<string, Dictionary<string, object>> probed = new Dictionary<string, Dictionary<string, object>>();

        static double? Num(object v)
        {
            if (v == null) return null;
            double d;
            return double.TryParse(Convert.ToString(v, Inv), NumberStyles.Float, Inv, out d) ? (double?)d : null;
        }

        // Codec, size, frames per second, length and bitrate of the first video stream (ffprobe).
        static Dictionary<string, object> Probe(FileInfo f)
        {
            string key = f.FullName + "|" + f.Length + "|" + f.LastWriteTimeUtc.Ticks;
            lock (probed)
            {
                Dictionary<string, object> hit;
                if (probed.TryGetValue(key, out hit)) return hit;
            }
            var d = new Dictionary<string, object>();
            string ffprobe = Tool("ffprobe");
            if (ffprobe != null)
            {
                string output;
                int code = Exec(ffprobe, "-v error -select_streams v:0 -show_entries stream=codec_name,width,height,r_frame_rate,bit_rate,duration:format=duration,bit_rate " +
                                         "-of json \"" + f.FullName + "\"", 15000, out output, null);
                var j = code == 0 ? Json.ParseObject(output) : null;
                var streams = Json.Arr(j, "streams");
                var st = streams.Length > 0 ? Json.Obj(streams[0]) : null;
                var fmt = Json.Obj(Json.Get(j, "format"));
                if (st != null)
                {
                    d["codec"] = Json.Str(st, "codec_name");
                    d["width"] = Json.Int(st, "width", 0);
                    d["height"] = Json.Int(st, "height", 0);
                    string[] r = (Json.Str(st, "r_frame_rate") ?? "").Split('/');
                    double num, den = 1;
                    if (r.Length >= 1 && double.TryParse(r[0], NumberStyles.Float, Inv, out num) &&
                        (r.Length < 2 || double.TryParse(r[1], NumberStyles.Float, Inv, out den)) && den > 0)
                        d["fps"] = Math.Round(num / den, 3);
                    double? dur = Num(Json.Get(st, "duration")) ?? Num(Json.Get(fmt, "duration"));
                    if (dur.HasValue) d["duration"] = Math.Round(dur.Value, 3);
                    double? br = Num(Json.Get(st, "bit_rate")) ?? Num(Json.Get(fmt, "bit_rate"));
                    if (br.HasValue) d["bitrate"] = Math.Round(br.Value);
                }
            }
            lock (probed) probed[key] = d;
            return d;
        }

        static FileInfo FindFile(string name)
        {
            if (string.IsNullOrEmpty(name) || !Directory.Exists(FilesDir)) return null;
            foreach (var f in new DirectoryInfo(FilesDir).GetFiles())
                if (f.Name == name && Extensions.Contains(f.Extension.ToLowerInvariant())) return f;
            return null;
        }

        public static string SourcePath(string name)
        {
            var f = FindFile(name);
            return f == null ? null : f.FullName;
        }

        public static string ContentType(string path)
        {
            switch (Path.GetExtension(path).ToLowerInvariant())
            {
                case ".mp4": case ".m4v": return "video/mp4";
                case ".mov": return "video/quicktime";
                case ".webm": return "video/webm";
                case ".mkv": return "video/x-matroska";
                case ".ts": return "video/mp2t";
                default: return "application/octet-stream";
            }
        }

        public static Dictionary<string, object> Files()
        {
            var d = new Dictionary<string, object>();
            var list = new List<object>();
            if (Directory.Exists(FilesDir))
            {
                foreach (var f in new DirectoryInfo(FilesDir).GetFiles().OrderBy(x => x.Name, StringComparer.OrdinalIgnoreCase))
                {
                    if (!Extensions.Contains(f.Extension.ToLowerInvariant())) continue;
                    var e = new Dictionary<string, object>(Probe(f));
                    e["name"] = f.Name;
                    e["size"] = f.Length;
                    list.Add(e);
                }
            }
            d["ok"] = true;
            d["files"] = list;
            d["dir"] = FilesDir;
            d["ffmpeg"] = Tool("ffmpeg") != null;
            return d;
        }

        // ------------------------------------------------------------ one session
        class Frame { public long Dts; public double Arrived; }

        class Session
        {
            public int Id;
            public string Phase = "starting";                // starting, running, stopping, ended
            public readonly Dictionary<string, object> Steps = new Dictionary<string, object>();
            public string Error, Warn, What = "";
            public Dictionary<string, object> Params = new Dictionary<string, object>();
            public Dictionary<string, object> Info = new Dictionary<string, object>();
            public DateTime Started = DateTime.Now;
            public readonly List<object> Rows = new List<object>();
            public readonly List<object> Lines = new List<object>();
            public Dictionary<string, object> Last;

            // what was asked
            public string File, LocalPath, RemoteName, Mode, Codec, Bitrate, Scale = "";
            public int Rate, Dscp, Port, JitterMs;
            public int TsPerPacket = 7;                    // MPEG-TS packets in each RTP packet: 1..7 = 200..1328 bytes
            // Pacing: the sender spreads its packets at Pace x the video's rate (with the headers) instead of one burst
            // per frame at the line rate, which a narrow radio drops. 0 = off.
            public double Pace;
            public int PaceKbps;
            public double Gop;
            public bool Once;
            public double NominalFps = 25;

            // processes, sockets, threads
            public volatile bool StopAsked, Finishing, Ended;
            public volatile bool RxStop;                     // the receiver's loop ends (after the sender's last packets)
            public volatile bool Beginning = true;           // Begin still runs: it ends the session itself when Stop was asked
            public Process Sender, Ffmpeg, Helper;
            public Socket Rx, Fwd;
            public IPEndPoint FwdTo;
            public Thread RxThread;
            public string SenderError;
            public volatile bool SenderStarted, SenderGone;
            public double SenderStartedAt;
            public readonly object M = new object();         // the numbers below

            // packets and frames that arrived (receiver thread; read under M for the row)
            public RtpStats Rtp;
            public PlayoutBuffer Order;
            public readonly TsCheck Ts = new TsCheck();
            public long DamagedPrev;
            // The RTP stream id (SSRC) the sender is told to use: packets of any other stream on the port (another
            // sender still sending here) are counted and kept away from the decoder, which cannot tell them apart.
            public readonly uint Ssrc = NewSsrc();
            public long Other, OtherPrev;
            public long Bytes, SecBytes, SecPkts, Frames, Keys;
            public double FirstPacketAt;
            public readonly Dictionary<long, Frame> Arrived = new Dictionary<long, Frame>();
            public readonly Queue<long> ArrivedOrder = new Queue<long>();
            public bool HaveTransit;
            public long LastDts;
            public double LastArrival, Jitter, JitterMax, JitterSum;
            public int JitterN;
            public double NetSum; public int NetN;

            // the picture
            public byte[] Jpeg;
            public long JpegN;
            public readonly Queue<double> JpegTimes = new Queue<double>();
            public readonly Queue<long> ShownPts = new Queue<long>();
            public long Shown, ShownPrev;
            public double LastShownAt, FreezeCounted;
            public bool InFreeze;
            public long Freezes, FreezesPrev;
            public double FreezeSec, FreezeSecPrev;
            public long DecErr, DecErrPrev;
            public double DelaySum, DelayMax, DelaySumAll, DelayMaxAll;
            public int DelayN; public long DelayNAll;
            public readonly List<double> Ahead = new List<double>();    // stream time minus this clock, of the frames shown

            // from the sender
            public Dictionary<string, object> Tx;
            public long PaceDrop;                            // packets the sender's pacing dropped (its queue was full)
            public long TxDts = -1; public double TxWall;
            public readonly List<long> Bases = new List<long>();
            public readonly Dictionary<string, double> Pings = new Dictionary<string, double>();
            public readonly List<double[]> Clock = new List<double[]>();   // { round trip, offset }
            public bool HaveOffset; public double Offset, RoundTrip;

            // totals of the last rows
            public long LostPrev, ReorderPrev, FramesPrev, KeysPrev;
            public double FpsSum; public int FpsN, Seconds;

            // the CSV for History
            public StreamWriter Csv;
            public string CsvName;
        }

        static readonly object gate = new object();
        static Session cur;
        static int nextId;
        static readonly Random rnd = new Random();
        static uint NewSsrc() { lock (rnd) return (uint)rnd.Next(1, int.MaxValue); }

        static long Diff33(long a, long b)
        {
            long d = (a - b) & 0x1FFFFFFFFL;
            return d >= 0x100000000L ? d - 0x200000000L : d;
        }

        static object R(double v, int digits)
        {
            if (double.IsNaN(v) || double.IsInfinity(v)) return null;
            return Math.Round(v, digits);
        }

        // ------------------------------------------------------------ state and events
        public static Dictionary<string, object> State()
        {
            Session s;
            lock (gate) s = cur;
            var d = new Dictionary<string, object>();
            d["ok"] = true;
            if (s == null) { d["phase"] = "idle"; return d; }
            lock (s.M)
            {
                d["id"] = s.Id;
                d["phase"] = s.Phase;
                d["steps"] = new Dictionary<string, object>(s.Steps);
                d["error"] = s.Error;
                d["warn"] = s.Warn;
                d["what"] = s.What;
                d["params"] = new Dictionary<string, object>(s.Params);
                d["info"] = s.Info;
                d["started"] = s.Started.ToString("o");
                d["rows"] = s.Rows.ToArray();
                d["lines"] = s.Lines.ToArray();
                d["csv"] = s.CsvName;
            }
            return d;
        }

        public static bool Busy
        {
            get { Session s; lock (gate) s = cur; return s != null && !s.Ended; }
        }

        static void Push(Session s)
        {
            var ev = new Dictionary<string, object>();
            ev["type"] = "video";
            ev["ev"] = "state";
            var st = State();
            st.Remove("rows");
            st.Remove("lines");
            ev["state"] = st;
            Hub.Broadcast(ev);
        }

        static void Step(Session s, string name, string state)
        {
            lock (s.M) s.Steps[name] = state;
            Push(s);
        }

        static void Say(Session s, string text, string color)
        {
            var line = new Dictionary<string, object>();
            line["t"] = text;
            line["c"] = color ?? "";
            lock (s.M) { s.Lines.Add(line); if (s.Lines.Count > 300) s.Lines.RemoveAt(0); }
            var ev = new Dictionary<string, object>(line);
            ev["type"] = "video";
            ev["ev"] = "log";
            Hub.Broadcast(ev);
        }

        // ------------------------------------------------------------ start
        static string Pick(Dictionary<string, object> b, string key, string def, string pattern)
        {
            string v = Json.Str(b, key);
            if (string.IsNullOrEmpty(v)) v = def;
            return Regex.IsMatch(v, pattern) ? v : null;
        }

        static double BitsPerSecond(string text)
        {
            string t = text.ToLowerInvariant();
            double mult = 1;
            if (t.EndsWith("k")) { mult = 1e3; t = t.Substring(0, t.Length - 1); }
            else if (t.EndsWith("m")) { mult = 1e6; t = t.Substring(0, t.Length - 1); }
            double v;
            return double.TryParse(t, NumberStyles.Float, Inv, out v) ? v * mult : 0;
        }

        // null when the session started (it then reports by events); else why not, with the HTTP code.
        public static string Start(Dictionary<string, object> b, out int code)
        {
            code = 400;
            var file = FindFile(Json.Str(b, "file"));
            if (file == null) return "Choose a video file from the folder.";
            var s = new Session();
            s.File = file.Name;
            s.LocalPath = file.FullName;
            s.RemoteName = Regex.Replace(file.Name, "[^A-Za-z0-9._-]", "_");
            s.Info = new Dictionary<string, object>(Probe(file));
            s.Mode = Pick(b, "mode", "copy", "^(copy|encode)$");
            s.Codec = Pick(b, "codec", "h264", "^(h264|h265)$");
            s.Bitrate = Pick(b, "bitrate", "2M", @"^\d+(\.\d+)?[kKmM]?$");
            if (s.Mode == null || s.Codec == null || s.Bitrate == null) return "Bad mode, codec or bitrate.";
            double bps = BitsPerSecond(s.Bitrate);
            if (bps < 50e3 || bps > 100e6) return "The bitrate must be between 50k and 100M.";
            string size = Pick(b, "size", "source", @"^(source|\d{2,4}x\d{2,4}|\d{3,4}p)$");
            if (size == null) return "Bad picture size.";
            s.Rate = Json.Int(b, "rate", 0);
            if (s.Rate < 0 || s.Rate > 60) return "The frame rate must be between 1 and 60 (or as in the file).";
            double? gop = Num(Json.Get(b, "gop") ?? "1");
            if (!gop.HasValue || gop.Value < 0.1 || gop.Value > 30) return "The keyframe interval must be between 0.1 and 30 seconds.";
            s.Gop = gop.Value;
            s.Dscp = Json.Int(b, "dscp", -1);
            if (s.Dscp < -1 || s.Dscp > 63) return "DSCP must be between 0 and 63.";
            s.TsPerPacket = Json.Int(b, "tsPerPacket", 7);
            if (s.TsPerPacket < 1 || s.TsPerPacket > 7) return "Bad packet size.";
            double? pace = Num(Json.Get(b, "pace") ?? "0");
            if (!pace.HasValue || !(pace.Value == 0 || (pace.Value >= 1.1 && pace.Value <= 5))) return "Bad pacing.";
            s.Pace = pace.Value;
            s.Port = Json.Int(b, "port", 5004);
            if (s.Port < 1024 || s.Port > 65535) return "The port must be between 1024 and 65535.";
            s.JitterMs = Json.Int(b, "jitter", 100);
            if (s.JitterMs < 0 || s.JitterMs > 3000) return "The jitter buffer must be between 0 and 3000 ms.";
            s.Once = Json.Bool(b, "once");

            // The size to send: as asked, or a height ("720p") with the width that keeps the file's shape.
            if (s.Mode == "encode" && size != "source")
            {
                int w, h;
                if (size.EndsWith("p"))
                {
                    h = int.Parse(size.Substring(0, size.Length - 1), Inv);
                    int sw = Json.Int(s.Info, "width", 0), sh = Json.Int(s.Info, "height", 0);
                    w = sw > 0 && sh > 0 ? (int)Math.Round(h * (double)sw / sh / 2) * 2 : (int)Math.Round(h * 16.0 / 9 / 2) * 2;
                }
                else
                {
                    string[] wh = size.Split('x');
                    w = int.Parse(wh[0], Inv);
                    h = int.Parse(wh[1], Inv);
                }
                if (w < 64 || h < 64 || w > 3840 || h > 2160) return "Bad picture size.";
                s.Scale = w + "x" + h;
            }
            if (s.Mode == "copy") { s.Rate = 0; s.Scale = ""; }

            if (s.Pace > 0)
            {
                // the video's rate: as asked when encoding, else the file's own; then what the packets add to it
                double video = s.Mode == "encode" ? bps : (Num(Json.Get(s.Info, "bitrate")) ?? 0);
                double wire = (40 + 188.0 * s.TsPerPacket) / (184.0 * s.TsPerPacket);
                double kbps = Math.Ceiling(video * s.Pace * wire / 1000);
                s.PaceKbps = video <= 0 ? 0 : (int)Math.Max(50, Math.Min(200000, kbps));
            }

            double? fileFps = Num(Json.Get(s.Info, "fps"));
            s.NominalFps = s.Rate > 0 ? s.Rate : (fileFps.HasValue && fileFps.Value > 1 ? fileFps.Value : 25);

            var p = s.Params;
            p["file"] = s.File; p["mode"] = s.Mode; p["codec"] = s.Codec; p["bitrate"] = s.Bitrate; p["size"] = size;
            p["scale"] = s.Scale; p["rate"] = s.Rate; p["gop"] = s.Gop; p["dscp"] = s.Dscp; p["port"] = s.Port; p["packetBytes"] = 12 + 188 * s.TsPerPacket;
            p["pace"] = s.Pace; p["paceKbps"] = s.PaceKbps;
            p["jitter"] = s.JitterMs; p["once"] = s.Once;
            foreach (string k in new[] { "file", "receiver", "sender", "picture" }) s.Steps[k] = "pending";

            lock (gate)
            {
                if (cur != null && !cur.Ended) { code = 409; return "A video session is already running."; }
                if (LinkCheck.Running) { code = 409; return "Wait for the link check to finish."; }
                Job j = Jobs.Current;
                if (j != null && j.Running && j.Kind == "setup") { code = 409; return "Wait for the network setup to finish."; }
                s.Id = ++nextId;
                s.Started = DateTime.Now;          // now, not when the file's details were read (ffprobe can take seconds)
                cur = s;
            }
            Log.Write("video " + s.Id + ": " + s.File + " " + s.Mode + (s.Mode == "encode" ? " " + s.Codec + " " + s.Bitrate + " " + s.Scale + " rate " + s.Rate : "") + ", port " + s.Port
                      + (s.Pace > 0 ? ", paced " + (s.PaceKbps > 0 ? s.PaceKbps + " kbit/s" : "off (the file's rate is not known)") : ""));
            var t = new Thread(delegate ()
            {
                try { Begin(s); }
                catch (Exception e) { Log.Write("video start: " + e); Fail(s, null, "Could not start: " + e.Message); }
                s.Beginning = false;
                if (s.StopAsked) Finish(s);
            });
            t.IsBackground = true;
            t.Start();
            code = 200;
            return null;
        }

        static void Fail(Session s, string step, string message)
        {
            lock (s.M)
            {
                if (s.Error == null) s.Error = message;
                if (step != null) s.Steps[step] = "fail";
            }
            Log.Write("video " + s.Id + " failed: " + message);
            Say(s, message, "Red");
            Finish(s);
        }

        internal static string SshOptions(string addr)
        {
            return "-o BatchMode=yes -o ConnectTimeout=8 -o LogLevel=ERROR -o StrictHostKeyChecking=accept-new " +
                   "-o ServerAliveInterval=5 -o ServerAliveCountMax=3 -o HostName=" + addr;
        }

        // The test sender's command line: the program, and the arguments it starts with.
        static void SplitCommand(string command, out string exe, out string rest)
        {
            string cmd = command.Trim();
            if (File.Exists(cmd)) { exe = cmd; rest = ""; }
            else if (cmd.StartsWith("\"")) { int q = cmd.IndexOf('"', 1); exe = cmd.Substring(1, q - 1); rest = cmd.Substring(q + 1); }
            else { int sp = cmd.IndexOf(' '); exe = sp < 0 ? cmd : cmd.Substring(0, sp); rest = sp < 0 ? "" : cmd.Substring(sp); }
            rest = rest.Trim();
        }

        // ------------------------------------------------------------ the original, as sent
        // When the Jetson re-encodes, the Original window shows one pass of the file encoded by the Jetson itself, with
        // the session's values: what went into the link. A difference from the received picture then comes from the link,
        // not from the encoder. The copy is made before the stream starts (the link is idle then), converted for the
        // window's player (H.264, near lossless: the player may not have H.265), and kept here per file and values.
        const double SentCopyMaxMb = 30;
        static string SentDir { get { return Path.Combine(App.DataDir, "sent"); } }

        static string SentKey(Session s)
        {
            var fi = new FileInfo(s.LocalPath);
            string id = string.Join("|", new[] { s.File, fi.Length.ToString(Inv), fi.LastWriteTimeUtc.Ticks.ToString(Inv), s.Codec, s.Bitrate.ToLowerInvariant(),
                                                 s.Scale, s.Rate.ToString(Inv), s.Gop.ToString("0.###", Inv), SenderOverride == null ? "jetson" : "test" });
            using (var sha = SHA1.Create())
                return BitConverter.ToString(sha.ComputeHash(Encoding.UTF8.GetBytes(id))).Replace("-", "").Substring(0, 20).ToLowerInvariant();
        }

        // The copy of that key, or null.
        internal static string SentPath(string key)
        {
            if (key == null || !Regex.IsMatch(key, "^[0-9a-f]{20}$")) return null;
            string path = Path.Combine(SentDir, key + ".mp4");
            return File.Exists(path) ? path : null;
        }

        static void SetOriginal(Session s, string key, string note)
        {
            lock (s.M)
            {
                s.Params["original"] = key != null ? "sent" : "file";
                s.Params["sentCopy"] = key;
                s.Params["originalNote"] = note;
            }
            if (note != null) Say(s, note, "Yellow");
            Push(s);
        }

        static void PrepareSentCopy(Session s, bool real, string addr)
        {
            if (s.Mode != "encode") { SetOriginal(s, null, null); return; }     // as is: the file is what is sent
            string key = SentKey(s);
            if (SentPath(key) != null) { SetOriginal(s, key, null); return; }
            double dur = Num(Json.Get(s.Info, "duration")) ?? 0;
            if (dur <= 0 || dur * BitsPerSecond(s.Bitrate) / 8 / 1e6 > SentCopyMaxMb)
            {
                SetOriginal(s, null, "The file is too long for a copy as sent (more than 30 MB once encoded): the original window shows the file.");
                return;
            }
            string ffmpeg = Tool("ffmpeg");
            if (ffmpeg == null) { SetOriginal(s, null, null); return; }              // the receiver step says what is missing

            Say(s, string.Format(Inv, "Encoding a copy as sent on the Jetson ({0:0.#} s of video), for the original window", dur), "");
            string ext = s.Codec == "h265" ? "h265" : "h264";
            string raw = Path.Combine(SentDir, key + ".part." + ext), part = Path.Combine(SentDir, key + ".part.mp4");
            try
            {
                Directory.CreateDirectory(SentDir);
                var a = new StringBuilder(" --mode encode --codec ").Append(s.Codec).Append(" --bitrate ").Append(s.Bitrate)
                    .Append(" --gop ").Append(s.Gop.ToString("0.###", Inv));
                if (s.Scale != "") a.Append(" --scale ").Append(s.Scale);
                if (s.Rate > 0) a.Append(" --rate ").Append(s.Rate);
                int timeout = (int)Math.Max(60000, dur * 3000), code;
                string output, copyOut;
                if (real)
                {
                    string remote = "video_stream/logs/sent_copy." + ext;
                    code = Exec("ssh", "-n " + SshOptions(addr) + " jetson \"python3 -u video_stream/video_tx.py --events --encode-only " + remote +
                                       " --file video_stream/videos/" + s.RemoteName + a + "\"", timeout, out output, p => s.Helper = p);
                    if (s.StopAsked) return;
                    if (code != 0 || !output.Contains("\"encoded\""))
                    {
                        Log.Write("video " + s.Id + ": copy as sent failed (" + code + "): " + Last(output));
                        SetOriginal(s, null, "The copy as sent could not be made on the Jetson: the original window shows the file.");
                        return;
                    }
                    if (Exec("scp", "-q " + SshOptions(addr) + " jetson:" + remote + " \"" + raw + "\"", 300000, out copyOut, p => s.Helper = p) != 0 || !File.Exists(raw))
                    {
                        if (s.StopAsked) return;
                        SetOriginal(s, null, "The copy as sent could not be copied to this PC: the original window shows the file.");
                        return;
                    }
                }
                else
                {
                    string exe, rest;
                    SplitCommand(SenderOverride, out exe, out rest);
                    code = Exec(exe, rest + " --events --encode-only \"" + raw + "\" --file \"" + s.LocalPath + "\"" + a, timeout, out output, p => s.Helper = p);
                    if (s.StopAsked) return;
                    if (code != 0 || !File.Exists(raw))
                    {
                        Log.Write("video " + s.Id + ": copy as sent failed (" + code + "): " + Last(output));
                        SetOriginal(s, null, "The copy as sent could not be made on the Jetson: the original window shows the file.");
                        return;
                    }
                }
                if (s.StopAsked) return;
                // the frame rate the encoder used (the raw stream has no timestamps)
                double fps = s.NominalFps;
                Match m = Regex.Match(output, "\"fps\":\\s*([0-9.]+)");
                double f;
                if (m.Success && double.TryParse(m.Groups[1].Value, NumberStyles.Float, Inv, out f) && f > 1 && f <= 120) fps = f;
                code = Exec(ffmpeg, "-y -hide_banner -loglevel error -f " + (ext == "h265" ? "hevc" : "h264") + " -framerate " + fps.ToString("0.###", Inv) +
                                    " -i \"" + raw + "\" -an -c:v libx264 -preset veryfast -crf 6 -pix_fmt yuv420p -movflags +faststart \"" + part + "\"",
                            300000, out output, p => s.Helper = p);
                if (s.StopAsked) return;
                if (code != 0 || !File.Exists(part) || new FileInfo(part).Length < 1000)
                {
                    SetOriginal(s, null, "The copy as sent could not be converted on this PC: the original window shows the file.");
                    return;
                }
                string done = Path.Combine(SentDir, key + ".mp4");
                if (File.Exists(done)) File.Delete(done);
                File.Move(part, done);
                foreach (var old in new DirectoryInfo(SentDir).GetFiles("*.mp4").Where(x => !x.Name.Contains(".part.")).OrderByDescending(x => x.LastWriteTimeUtc).Skip(20)) old.Delete();
                SetOriginal(s, key, null);
                Say(s, "The original window shows the copy as sent", "Green");
            }
            catch (Exception e)
            {
                Log.Write("video " + s.Id + ": copy as sent: " + e.Message);
                SetOriginal(s, null, "The copy as sent could not be converted on this PC: the original window shows the file.");
            }
            finally
            {
                try { if (File.Exists(raw)) File.Delete(raw); } catch { }
                try { if (File.Exists(part)) File.Delete(part); } catch { }
            }
        }

        static string Last(string output)
        {
            var lines = (output ?? "").Split(new[] { '\n' }, StringSplitOptions.RemoveEmptyEntries);
            return lines.Length == 0 ? "" : lines[lines.Length - 1].Trim();
        }

        static void Begin(Session s)
        {
            Push(s);
            string host = "127.0.0.1", addr = "";
            bool real = SenderOverride == null;

            // 1. the file on the Jetson
            Step(s, "file", "active");
            if (real)
            {
                string active;
                string why = Target(() => s.StopAsked, out addr, out host, out active);
                if (s.StopAsked) return;
                lock (s.M) { s.Params["profile"] = active; s.Params["pcIp"] = host; }
                if (why != null) { Fail(s, "file", why); return; }
                string output;
                int code = Exec("ssh", "-n " + SshOptions(addr) + " jetson \"" + StopLeftovers + "mkdir -p video_stream/videos video_stream/logs; echo E=$(grep -c -- --encode-only video_stream/video_tx.py 2>/dev/null); " +
                                       "echo S=$(stat -c %s video_stream/videos/" + s.RemoteName + " 2>/dev/null)\"", 25000, out output, p => s.Helper = p);
                if (s.StopAsked) return;
                Match has = Regex.Match(output, @"^E=(\d*)\s*$", RegexOptions.Multiline), size = Regex.Match(output, @"^S=(\d*)\s*$", RegexOptions.Multiline);
                if (code == 255 || code < 0 || !has.Success) { Fail(s, "file", "No SSH connection to the Jetson (" + addr + ")."); return; }
                if (has.Groups[1].Value == "" || has.Groups[1].Value == "0")
                {
                    Fail(s, "file", "The video sender on the Jetson is older than this app. Press Deploy on the Jetson page, then send again.");
                    return;
                }
                long remote;
                if (!size.Success || !long.TryParse(size.Groups[1].Value, out remote)) remote = -1;
                long local = new FileInfo(s.LocalPath).Length;
                if (remote != local)
                {
                    Say(s, string.Format(Inv, "Copying {0} ({1:0.0} MB) to the Jetson", s.File, local / 1048576.0), "");
                    code = Exec("scp", "-q " + SshOptions(addr) + " \"" + s.LocalPath + "\" jetson:video_stream/videos/" + s.RemoteName, 600000, out output, p => s.Helper = p);
                    if (s.StopAsked) return;
                    if (code != 0) { Fail(s, "file", "Copying the file to the Jetson failed (scp exit " + code + ")."); return; }
                }
                Step(s, "file", "done");
            }
            else Step(s, "file", "skip");
            PrepareSentCopy(s, real, addr);
            if (s.StopAsked) return;

            // 2. the receiver and the decoder here
            Step(s, "receiver", "active");
            string ffmpeg = Tool("ffmpeg");
            if (ffmpeg == null)
            {
                Fail(s, "receiver", "ffmpeg was not found on this PC. Copy the tools\\ffmpeg folder from a PC that has it, or (with internet): winget install --id Gyan.FFmpeg -e");
                return;
            }
            try
            {
                s.Rx = new Socket(AddressFamily.InterNetwork, SocketType.Dgram, ProtocolType.Udp);
                s.Rx.ReceiveBufferSize = 8 * 1024 * 1024;
                NoReset(s.Rx);
                s.Rx.Bind(new IPEndPoint(IPAddress.Any, s.Port));
            }
            catch (SocketException)
            {
                Fail(s, "receiver", "UDP port " + s.Port + " is in use on this PC. Close the other video receiver first.");
                return;
            }
            int fwdPort;
            using (var probe = new Socket(AddressFamily.InterNetwork, SocketType.Dgram, ProtocolType.Udp))
            {
                probe.Bind(new IPEndPoint(IPAddress.Loopback, 0));
                fwdPort = ((IPEndPoint)probe.LocalEndPoint).Port;
            }
            s.Fwd = new Socket(AddressFamily.InterNetwork, SocketType.Dgram, ProtocolType.Udp);
            NoReset(s.Fwd);
            s.FwdTo = new IPEndPoint(IPAddress.Loopback, fwdPort);
            s.Rtp = new RtpStats(s.JitterMs / 1000.0);
            s.Order = new PlayoutBuffer(s.JitterMs / 1000.0, delegate (byte[] d, int n)
            {
                s.Ts.Feed(d, n);                                 // the receiver's thread, under s.M
                try { s.Fwd.SendTo(d, 0, n, SocketFlags.None, s.FwdTo); } catch { }
            });
            OpenCsv(s);
            StartFfmpeg(s, ffmpeg, fwdPort);
            s.RxThread = new Thread(delegate () { try { Receive(s); } catch (Exception e) { Log.Write("video receive: " + e); } });
            s.RxThread.IsBackground = true;
            s.RxThread.Start();
            Step(s, "receiver", "done");
            if (s.StopAsked) return;

            // 3. the sender on the Jetson
            Step(s, "sender", "active");
            var a = new StringBuilder("--events --file ");
            a.Append(real ? "video_stream/videos/" + s.RemoteName : "\"" + s.LocalPath + "\"");
            a.Append(" --mode ").Append(s.Mode);
            if (s.Mode == "encode")
            {
                a.Append(" --codec ").Append(s.Codec).Append(" --bitrate ").Append(s.Bitrate).Append(" --gop ").Append(s.Gop.ToString("0.###", Inv));
                if (s.Scale != "") a.Append(" --scale ").Append(s.Scale);
                if (s.Rate > 0) a.Append(" --rate ").Append(s.Rate);
            }
            if (s.Dscp >= 0) a.Append(" --dscp ").Append(s.Dscp);
            if (s.TsPerPacket != 7) a.Append(" --ts-per-packet ").Append(s.TsPerPacket);
            if (s.PaceKbps > 0) a.Append(" --pace-kbps ").Append(s.PaceKbps);
            if (s.Once) a.Append(" --once");
            a.Append(" --host ").Append(host).Append(" --port ").Append(s.Port);
            a.Append(" --ssrc ").Append(s.Ssrc).Append(" --watchdog 20");      // the app sends a clock line every 5 s
            ProcessStartInfo psi;
            if (real)
            {
                string stamp = s.Started.ToString("yyyy-MM-dd_HHmmss");
                string remote = "ls -1 video_stream/logs/jetson_tx_*.csv 2>/dev/null | sort -r | tail -n +100 | xargs -r rm -f; " +
                                "exec python3 -u video_stream/video_tx.py " + a + " --csv video_stream/logs/jetson_tx_" + stamp + ".csv";
                psi = new ProcessStartInfo("ssh", SshOptions(addr) + " jetson \"" + remote + "\"");
            }
            else
            {
                string exe, rest;
                SplitCommand(SenderOverride, out exe, out rest);
                psi = new ProcessStartInfo(exe, rest + " " + a);
            }
            psi.UseShellExecute = false; psi.CreateNoWindow = true;
            psi.RedirectStandardInput = true; psi.RedirectStandardOutput = true; psi.RedirectStandardError = true;
            psi.StandardOutputEncoding = new UTF8Encoding(false);
            psi.StandardErrorEncoding = new UTF8Encoding(false);
            try { s.Sender = Process.Start(psi); }
            catch (Exception e) { Fail(s, "sender", "Could not start the sender: " + e.Message); return; }
            KillOnExitJob.Add(s.Sender);
            var errT = new Thread(delegate () { SenderErrors(s); });
            var outT = new Thread(delegate () { SenderOutput(s); });
            var clockT = new Thread(delegate () { ClockLoop(s); });
            errT.IsBackground = outT.IsBackground = clockT.IsBackground = true;
            errT.Start(); outT.Start(); clockT.Start();
        }

        // Where the Jetson is reached over SSH, and the address it sends to: this PC's address in the
        // active profile, so the stream crosses the link under test and not the management cable.
        // null when both are known; else why not.
        // Senders this app started that are still running on the Jetson: when the link dropped mid-session, the
        // Jetson does not notice that the SSH session is gone, and its sender may go on sending to this PC for many
        // minutes (into the next session, on the same port). Only the app's own, as the app starts them: "python3 -u
        // video_stream/video_tx.py --events" (the .bat tools run it without --events) and udp_check.py. Anchored at
        // the start of the command line, so it never matches the shell that runs pkill (its line holds these names too).
        internal const string StopLeftovers = "pkill -f '^python3 -u video_stream/(video_tx\\.py --events|udp_check\\.py)'; sleep 0.3; ";

        internal static string Target(Func<bool> stop, out string addr, out string host, out string profile)
        {
            addr = ""; host = ""; profile = "";
            // The address comes from the status check, which runs every 3 seconds: right after the
            // app opened (or after a cable was moved) its answer may not be there yet.
            for (int i = 0; i < 16 && addr == "" && !stop(); i++)
            {
                addr = Json.Str(Json.Obj(Json.Get(Monitor.Status, "links")), "sshAddr") ?? "";
                if (addr == "") Thread.Sleep(500);
            }
            if (addr == "") return "The Jetson does not answer over SSH.";
            var profiles = Json.Obj(Json.Get(Profiles.Load(), "profiles"));
            profile = Json.Str(Profiles.LastRun(), "profile");
            if (profile == null || Json.Get(profiles, profile) == null) profile = "lan";
            host = Json.Str(Json.Obj(Json.Get(Json.Obj(Json.Get(profiles, profile)), "pc")), "ip") ?? "";
            string h = host;
            if (h == "" || !Monitor.PcAddresses().Any(x => x.StartsWith(h + "/")))
                return "This PC does not have the profile's address " + host + ". Run Setup network first.";
            return null;
        }

        // Windows' timer ticks every 15.6 ms unless a program asks for more: asked for 1 ms while the
        // receiver runs, so the jitter buffer hands the packets on when they are due and not in lumps.
        [System.Runtime.InteropServices.DllImport("winmm.dll")]
        internal static extern uint timeBeginPeriod(uint ms);
        [System.Runtime.InteropServices.DllImport("winmm.dll")]
        internal static extern uint timeEndPeriod(uint ms);

        [System.Runtime.InteropServices.DllImport("kernel32.dll")]
        static extern bool SetHandleInformation(IntPtr handle, uint mask, uint flags);

        // Windows reports an ICMP "port unreachable" as an error on the next UDP call: switched off.
        // And the socket stays this process's own: a child (ffmpeg, ssh) that inherited it would keep
        // the port taken after it is closed here.
        internal static void NoReset(Socket sock)
        {
            try { sock.IOControl(unchecked((int)0x9800000C), new byte[] { 0, 0, 0, 0 }, null); } catch { }
            try { SetHandleInformation(sock.Handle, 1, 0); } catch { }
        }

        // ------------------------------------------------------------ the sender's output
        static void SenderErrors(Session s)
        {
            try
            {
                string line;
                while ((line = s.Sender.StandardError.ReadLine()) != null)
                    if (line.Trim() != "" && !Regex.IsMatch(line, @"^(NvMM|NVMEDIA|Opening in BLOCKING|H26[45]: |Framerate set|===== )")) Say(s, line.TrimEnd(), "DarkGray");
            }
            catch { }
        }

        static void SenderOutput(Session s)
        {
            try
            {
                string line;
                while ((line = s.Sender.StandardOutput.ReadLine()) != null)
                {
                    double now = Now();
                    if (line.StartsWith("##TG "))
                    {
                        var ev = Json.ParseObject(line.Substring(5));
                        if (ev != null) OnSenderEvent(s, ev, now);
                        continue;
                    }
                    line = Regex.Replace(line, @"\x1b\[[0-9;]*m", "").TrimEnd();
                    if (line != "" && !Regex.IsMatch(line, @"^(NvMM|NVMEDIA|Opening in BLOCKING|H26[45]: |Framerate set|===== )")) Say(s, line, "");
                }
            }
            catch { }
            int code = -1;
            try { s.Sender.WaitForExit(5000); code = s.Sender.ExitCode; } catch { }
            s.SenderGone = true;
            Log.Write("video " + s.Id + ": the sender ended, exit code " + code);
            if (s.Finishing) return;
            if (code != 0)
            {
                string why = s.SenderError ?? (code == 255 && SenderOverride == null ? "The SSH connection to the Jetson was lost." : "The sender on the Jetson stopped (exit code " + code + ").");
                Fail(s, s.SenderStarted ? null : "sender", why);
                return;
            }
            Thread.Sleep(400);     // the last packets and frames
            Finish(s);
        }

        static void OnSenderEvent(Session s, Dictionary<string, object> ev, double now)
        {
            switch (Json.Str(ev, "type"))
            {
                case "start":
                    {
                        double? fps = Num(Json.Get(ev, "fps"));
                        lock (s.M)
                        {
                            s.What = Json.Str(ev, "what") ?? "";
                            if (fps.HasValue && fps.Value > 1) s.NominalFps = fps.Value;
                            s.Steps["sender"] = "done";
                            if ((string)s.Steps["picture"] == "pending") s.Steps["picture"] = "active";
                            if (s.Phase == "starting") s.Phase = "running";
                            s.SenderStartedAt = now;
                        }
                        s.SenderStarted = true;
                        Push(s);
                        break;
                    }
                case "loop":
                    {
                        double? b = Num(Json.Get(ev, "base"));
                        if (b.HasValue) lock (s.M) { s.Bases.Add((long)b.Value); if (s.Bases.Count > 50) s.Bases.RemoveAt(0); }
                        break;
                    }
                case "tx":
                    {
                        double? dts = Num(Json.Get(ev, "dts")), wall = Num(Json.Get(ev, "wall"));
                        var tx = new Dictionary<string, object>(ev);
                        tx.Remove("type"); tx.Remove("dts"); tx.Remove("wall");
                        lock (s.M)
                        {
                            s.Tx = tx;
                            double? pd = Num(Json.Get(ev, "pace_drop"));
                            if (pd.HasValue && pd.Value > 0) s.PaceDrop += (long)pd.Value;
                            if (dts.HasValue && wall.HasValue) { s.TxDts = (long)dts.Value; s.TxWall = wall.Value; }
                        }
                        break;
                    }
                case "clock":
                    {
                        string id = Json.Str(ev, "id") ?? "";
                        double? t2 = Num(Json.Get(ev, "t"));
                        lock (s.M)
                        {
                            double t1;
                            if (!t2.HasValue || !s.Pings.TryGetValue(id, out t1)) break;
                            s.Pings.Remove(id);
                            // the Jetson's clock minus this one, assuming the question and the answer took equally long
                            s.Clock.Add(new[] { now - t1, t2.Value - (t1 + now) / 2 });
                            if (s.Clock.Count > 12) s.Clock.RemoveAt(0);
                            double[] best = s.Clock.OrderBy(c => c[0]).First();
                            s.RoundTrip = best[0];
                            s.Offset = best[1];
                            s.HaveOffset = true;
                        }
                        break;
                    }
                case "error":
                    s.SenderError = Json.Str(ev, "text");
                    break;
            }
        }

        // Asks the sender for its clock: a few times at the start, then every 5 seconds.
        static void ClockLoop(Session s)
        {
            int n = 0;
            while (!s.Finishing && !s.SenderGone)
            {
                Thread.Sleep(n < 8 ? 300 : 5000);
                if (!s.SenderStarted || s.Finishing || s.SenderGone) continue;
                string id = (++n).ToString(Inv);
                try
                {
                    byte[] b = Encoding.ASCII.GetBytes("t " + id + "\n");
                    Stream st = s.Sender.StandardInput.BaseStream;
                    lock (s.M) { if (s.Pings.Count > 20) s.Pings.Clear(); s.Pings[id] = Now(); }
                    st.Write(b, 0, b.Length);
                    st.Flush();
                }
                catch { return; }
            }
        }

        // ------------------------------------------------------------ ffmpeg: the picture
        static void StartFfmpeg(Session s, string ffmpeg, int port)
        {
            // In: the packets, already in order. Out: one JPEG per decoded frame on stdout ("mpjpeg"),
            // and on stderr showinfo's line per frame with its timestamp (-copyts: as in the stream).
            // The stream is described in an SDP file: given a bare rtp:// address, ffmpeg spends the first
            // packet on finding out what the stream is and opens its socket again, and so loses the file's
            // first keyframe; the picture would start only at the next one. "-fflags nobuffer" does the same.
            // "-listen_timeout": without it ffmpeg gives up when the first packet takes more than 10 seconds.
            string sdp = Path.Combine(App.DataDir, "video.sdp");
            File.WriteAllText(sdp, "v=0\no=- 0 0 IN IP4 127.0.0.1\ns=Traffic Generator\nc=IN IP4 127.0.0.1\nt=0 0\nm=video " + port + " RTP/AVP 33\n", new UTF8Encoding(false));
            string args = "-hide_banner -nostats -loglevel info -flags low_delay -probesize " + (Environment.GetEnvironmentVariable("TG_VIDEO_PROBE") ?? "100000") + " -analyzeduration 0 -fpsprobesize 0 " +
                          "-reorder_queue_size 0 -listen_timeout 86400 -protocol_whitelist file,udp,rtp -i \"" + sdp + "\" -an -sn -copyts " +
                          "-vf \"showinfo=checksum=0,scale='min(1280,iw)':-2\" -fps_mode passthrough -c:v mjpeg -q:v 4 -threads 1 " +
                          "-flush_packets 1 -f mpjpeg pipe:1";
            var psi = new ProcessStartInfo(ffmpeg, args);
            psi.UseShellExecute = false; psi.CreateNoWindow = true;
            psi.RedirectStandardInput = true; psi.RedirectStandardOutput = true; psi.RedirectStandardError = true;
            psi.StandardErrorEncoding = new UTF8Encoding(false);
            s.Ffmpeg = Process.Start(psi);
            KillOnExitJob.Add(s.Ffmpeg);
            Process p = s.Ffmpeg;
            var outT = new Thread(delegate () { try { Pictures(s, p); } catch (Exception e) { Log.Write("video pictures: " + e.Message); } });
            var errT = new Thread(delegate () { try { FfmpegLog(s, p); } catch (Exception e) { Log.Write("video ffmpeg log: " + e.Message); } });
            outT.IsBackground = errT.IsBackground = true;
            outT.Start();
            errT.Start();
        }

        static void Pictures(Session s, Process p)
        {
            var r = new ByteReader(p.StandardOutput.BaseStream);
            while (true)
            {
                int length = -1;
                string line;
                while ((line = r.ReadLine()) != null)
                {
                    if (line == "" && length >= 0) break;
                    if (line.StartsWith("Content-length:", StringComparison.OrdinalIgnoreCase)) int.TryParse(line.Substring(15).Trim(), out length);
                }
                if (line == null || length <= 0 || length > 50 * 1024 * 1024) break;
                byte[] jpeg = r.ReadExact(length);
                if (jpeg == null) break;
                double now = Now();
                bool first;
                lock (s.M)
                {
                    first = s.JpegN == 0;
                    s.Jpeg = jpeg;
                    s.JpegN++;
                    s.JpegTimes.Enqueue(now);
                    Pair(s);
                    if (first) s.Steps["picture"] = "done";
                    System.Threading.Monitor.PulseAll(s.M);
                }
                if (first) Push(s);
            }
            if (!s.Finishing)
            {
                int code = -1;
                try { p.WaitForExit(2000); code = p.ExitCode; } catch { }
                Say(s, "The decoder (ffmpeg) stopped, exit code " + code + ". The counting continues without a picture.", "Yellow");
                lock (s.M) { if ((string)s.Steps["picture"] != "done") s.Steps["picture"] = "fail"; System.Threading.Monitor.PulseAll(s.M); }
                Push(s);
            }
        }

        static readonly Regex showinfo = new Regex(@"Parsed_showinfo.*\bpts:\s*(-?\d+)", RegexOptions.Compiled);
        // The decoder's complaints about broken data: H.264 and H.265 (HEVC) wordings.
        static readonly Regex decodeError = new Regex(
            @"error while decoding|concealing|corrupt|Invalid NAL|missing picture|no frame!|decode_slice|Could not find ref|mmco: unref|" +
            @"undecodable NALU|Error constructing the frame RPS|cabac decode|Missing reference picture|reference picture missing|" +
            @"Error parsing NAL unit|[PSV]PS id out of range|[PSV]PS \d+ does not exist|Two slices reporting being the first|Duplicate POC|" +
            @"Invalid data found|out of range|illegal|non-existing PPS|Error splitting the input into NAL units",
            RegexOptions.Compiled | RegexOptions.IgnoreCase);

        static void FfmpegLog(Session s, Process p)
        {
            string line;
            while ((line = p.StandardError.ReadLine()) != null)
            {
                Match m = showinfo.Match(line);
                if (m.Success)
                {
                    long pts;
                    if (long.TryParse(m.Groups[1].Value, out pts)) lock (s.M) { s.ShownPts.Enqueue(pts & 0x1FFFFFFFFL); Pair(s); }
                }
                else if (decodeError.IsMatch(line)) lock (s.M) { if (s.JpegN > 0) s.DecErr++; }     // before the first picture: the decoder waiting for a keyframe
            }
        }

        // The n-th JPEG and the n-th showinfo line are the same frame. Called under s.M.
        static void Pair(Session s)
        {
            while (s.JpegTimes.Count > 0 && s.ShownPts.Count > 0) Shown(s, s.ShownPts.Dequeue(), s.JpegTimes.Dequeue());
            while (s.JpegTimes.Count > 300) s.JpegTimes.Dequeue();
            while (s.ShownPts.Count > 300) s.ShownPts.Dequeue();
        }

        static double FreezeLimit(Session s) { return Math.Max(0.2, 3.0 / s.NominalFps); }

        // A frame is on the screen (frame == true), or just the time passing (once a second). Under s.M.
        static void Freeze(Session s, double now, bool frame)
        {
            if (s.LastShownAt > 0)
            {
                double gap = now - s.LastShownAt;
                if (gap > FreezeLimit(s))
                {
                    if (!s.InFreeze) { s.InFreeze = true; s.Freezes++; s.FreezeCounted = 0; }
                    s.FreezeSec += gap - s.FreezeCounted;
                    s.FreezeCounted = gap;
                }
            }
            if (frame) { s.InFreeze = false; s.FreezeCounted = 0; s.LastShownAt = now; }
        }

        static void Shown(Session s, long pts, double at)
        {
            s.Shown++;
            Freeze(s, at, true);
            s.Ahead.Add(pts / 90000.0 - at);
            if (s.Ahead.Count > 120) s.Ahead.RemoveAt(0);
            Frame f;
            if (s.Arrived.TryGetValue(pts, out f) && s.HaveOffset && s.TxDts >= 0)
            {
                double sent = s.TxWall + Diff33(f.Dts, s.TxDts) / 90000.0 - s.Offset;     // on this PC's clock
                double delay = at - sent;
                if (delay > -1 && delay < 60)
                {
                    s.DelaySum += delay; s.DelayN++;
                    if (delay > s.DelayMax) s.DelayMax = delay;
                    s.DelaySumAll += delay; s.DelayNAll++;
                    if (delay > s.DelayMaxAll) s.DelayMaxAll = delay;
                }
            }
        }

        // The window's <img>: every new JPEG, as multipart/x-mixed-replace. Blocks until the session ends.
        public static void ServeStream(HttpResponse res)
        {
            Session s;
            lock (gate) s = cur;
            if (s == null || s.Ended) { res.Error(404, "No video session"); return; }
            Stream o = res.BeginStream("multipart/x-mixed-replace; boundary=tgframe");
            long sent = 0;
            try
            {
                while (true)
                {
                    byte[] jpeg;
                    lock (s.M)
                    {
                        while (s.JpegN == sent && !s.Ended) System.Threading.Monitor.Wait(s.M, 1000);
                        if (s.JpegN == sent) break;
                        jpeg = s.Jpeg;
                        sent = s.JpegN;
                    }
                    byte[] h = Encoding.ASCII.GetBytes("--tgframe\r\nContent-Type: image/jpeg\r\nContent-Length: " + jpeg.Length + "\r\n\r\n");
                    o.Write(h, 0, h.Length);
                    o.Write(jpeg, 0, jpeg.Length);
                    o.Write(new byte[] { 13, 10 }, 0, 2);
                    o.Flush();
                }
            }
            catch { }
        }

        // ------------------------------------------------------------ the receiver
        static long Ts33(byte[] d, int i)
        {
            return ((long)((d[i] >> 1) & 7) << 30) + ((long)d[i + 1] << 22) + ((long)(d[i + 2] >> 1) << 15) + ((long)d[i + 3] << 7) + (d[i + 4] >> 1);
        }

        // The frames that start in this packet: one PES per frame, a keyframe has the random access flag.
        static void ParseTs(Session s, byte[] d, int len, double now)
        {
            int off = 12 + 4 * (d[0] & 0x0F);
            if ((d[0] & 0x10) != 0 && len >= off + 4) off += 4 + 4 * ((d[off + 2] << 8) | d[off + 3]);
            for (; off + 188 <= len; off += 188)
            {
                if (d[off] != 0x47 || (d[off + 1] & 0x40) == 0) continue;
                int afc = (d[off + 3] >> 4) & 3, start = off + 4, end = off + 188;
                bool key = false;
                if ((afc & 2) != 0)
                {
                    int afLen = d[off + 4];
                    key = afLen > 0 && (d[off + 5] & 0x40) != 0;
                    start = off + 5 + afLen;
                }
                if ((afc & 1) == 0 || start + 9 > end) continue;
                if (d[start] != 0 || d[start + 1] != 0 || d[start + 2] != 1 || d[start + 3] < 0xE0 || d[start + 3] > 0xEF) continue;
                s.Frames++;
                if (key) s.Keys++;
                int flags = d[start + 7];
                if ((flags & 0x80) == 0 || start + 14 > end) continue;
                long pts = Ts33(d, start + 9);
                long dts = (flags & 0x40) != 0 && start + 19 <= end ? Ts33(d, start + 14) : pts;
                s.Arrived[pts] = new Frame { Dts = dts, Arrived = now };
                s.ArrivedOrder.Enqueue(pts);
                while (s.ArrivedOrder.Count > 900) s.Arrived.Remove(s.ArrivedOrder.Dequeue());

                // jitter (RFC 3550, 6.4.1) on the frames: how much their spacing on arrival differs from their timestamps
                if (s.HaveTransit)
                {
                    double step = Diff33(dts, s.LastDts) / 90000.0;
                    if (Math.Abs(step) < 5)
                    {
                        double dev = Math.Abs((now - s.LastArrival) - step);
                        s.Jitter += (dev - s.Jitter) / 16;
                        if (s.Jitter > s.JitterMax) s.JitterMax = s.Jitter;
                    }
                }
                s.HaveTransit = true;
                s.LastDts = dts;
                s.LastArrival = now;

                if (s.HaveOffset && s.TxDts >= 0)
                {
                    double net = now - (s.TxWall + Diff33(dts, s.TxDts) / 90000.0 - s.Offset);
                    if (net > -1 && net < 60) { s.NetSum += net; s.NetN++; }
                }
            }
        }

        static void Receive(Session s)
        {
            var buf = new byte[65536];
            try { timeBeginPeriod(1); } catch { }
            double nextTick = Now() + 1, due = 1;
            EndPoint from = new IPEndPoint(IPAddress.Any, 0);
            while (!s.RxStop)
            {
                double now = Now();
                int waitUs = (int)Math.Max(0, Math.Min(20000, Math.Min(nextTick - now, due) * 1e6));
                bool ready = false;
                try { ready = s.Rx.Poll(waitUs, SelectMode.SelectRead); }
                catch { break; }
                if (ready)
                {
                    int n;
                    try { n = s.Rx.ReceiveFrom(buf, 0, buf.Length, SocketFlags.None, ref from); }
                    catch (SocketException) { continue; }
                    catch (ObjectDisposedException) { break; }
                    now = Now();
                    lock (s.M)
                    {
                        if (n >= 12 && ((uint)buf[8] << 24) + ((uint)buf[9] << 16) + ((uint)buf[10] << 8) + buf[11] != s.Ssrc) s.Other++;
                        else
                        {
                            if (s.FirstPacketAt == 0) s.FirstPacketAt = now;
                            s.SecBytes += n;
                            s.SecPkts++;
                            if (s.Rtp.Feed(buf, n, now))
                            {
                                ParseTs(s, buf, n, now);
                                s.Order.Add(buf, n, now);
                            }
                        }
                        due = s.Order.Release(now);
                    }
                }
                else lock (s.M) due = s.Order.Release(now);
                if (now >= nextTick)
                {
                    nextTick += 1;
                    if (nextTick < now) nextTick = now + 1;
                    Tick(s, now);
                }
            }
            try { timeEndPeriod(1); } catch { }
        }

        static double Median(List<double> v)
        {
            var c = v.ToArray();
            Array.Sort(c);
            return c[c.Length / 2];
        }

        // One row: the last second. Written to the CSV, sent to the window, kept for a window opened later.
        static void Tick(Session s, double now)
        {
            var row = new Dictionary<string, object>();
            string csvLine;
            lock (s.M)
            {
                s.Rtp.ExpireOld(now);
                if (!s.StopAsked && !s.SenderGone && !s.Finishing) Freeze(s, now, false);
                long lost = s.Rtp.Lost - s.LostPrev, reorder = s.Rtp.Reordered - s.ReorderPrev;
                long fps = s.Frames - s.FramesPrev, keys = s.Keys - s.KeysPrev, shown = s.Shown - s.ShownPrev;
                long freezes = s.Freezes - s.FreezesPrev, decErr = s.DecErr - s.DecErrPrev;
                double freezeMs = (s.FreezeSec - s.FreezeSecPrev) * 1000;
                double mbps = s.SecBytes * 8 / 1e6;
                bool input = s.SecPkts > 0;
                if (input) { s.FpsSum += fps; s.FpsN++; s.JitterSum += s.Jitter; s.JitterN++; }
                s.Seconds++;
                long expected = s.Rtp.Received + s.Rtp.Lost;
                object delay = s.DelayN > 0 ? R(s.DelaySum / s.DelayN * 1000, 1) : null;
                object delayMax = s.DelayN > 0 ? R(s.DelayMax * 1000, 1) : null;
                object net = s.NetN > 0 ? R(s.NetSum / s.NetN * 1000, 1) : null;
                object jitter = s.HaveTransit && input ? R(s.Jitter * 1000, 2) : null;
                bool picture = s.Ffmpeg != null && !s.Ffmpeg.HasExited;

                // Where the file is now, had every frame come through: the usual lead of the stream's
                // timestamps over this clock (median of the frames shown), from the start of this pass.
                object pos = null, loopLen = null;
                if (s.Ahead.Count > 0 && s.Bases.Count > 0)
                {
                    long ptsNow = (long)((now + Median(s.Ahead)) * 90000.0) & 0x1FFFFFFFFL;
                    long b = s.Bases[0];
                    foreach (long x in s.Bases) if (Diff33(ptsNow, x) >= -9000) b = x;
                    double p = Diff33(ptsNow, b) / 90000.0;
                    if (p > -1 && p < 86400) pos = R(Math.Max(0, p), 3);
                }
                if (s.Bases.Count > 1) loopLen = R(Diff33(s.Bases[s.Bases.Count - 1], s.Bases[s.Bases.Count - 2]) / 90000.0, 3);

                string time = DateTime.Now.ToString("HH:mm:ss");
                row["t"] = time; row["n"] = s.Seconds; row["input"] = input;
                row["in_mbps"] = R(mbps, 3); row["pkt_s"] = s.SecPkts;
                row["lost"] = lost; row["lost_total"] = s.Rtp.Lost; row["lost_pct"] = expected > 0 ? R(100.0 * s.Rtp.Lost / expected, 3) : (object)0;
                row["reorder"] = reorder; row["reorder_total"] = s.Rtp.Reordered; row["late_total"] = s.Rtp.Late; row["dup_total"] = s.Rtp.Duplicates;
                row["packets"] = s.Rtp.Received;
                row["fps"] = fps; row["keyframes"] = keys; row["shown_fps"] = shown; row["picture"] = picture;
                row["jitter_ms"] = jitter; row["net_ms"] = net; row["delay_ms"] = delay; row["delay_max_ms"] = delayMax;
                row["freezes"] = freezes; row["freeze_ms"] = R(freezeMs, 0); row["freezes_total"] = s.Freezes; row["freeze_ms_total"] = R(s.FreezeSec * 1000, 0);
                row["frozen"] = s.InFreeze; row["dec_err"] = decErr; row["dec_err_total"] = s.DecErr;
                long damaged = s.Ts.Damaged - s.DamagedPrev;
                row["damaged"] = damaged; row["damaged_total"] = s.Ts.Damaged;
                row["bad_size_total"] = s.Ts.BadSize; row["ts_sync_total"] = s.Ts.BadSync; row["ts_cc_total"] = s.Ts.CcErrors;
                long other = s.Other - s.OtherPrev;
                row["other"] = other; row["other_total"] = s.Other;
                row["pos"] = pos; row["loop_len"] = loopLen;
                row["clock_ms"] = s.HaveOffset ? R(s.RoundTrip * 1000, 1) : null;
                row["tx"] = s.Tx;
                s.Rows.Add(row);
                if (s.Rows.Count > KeepRows) s.Rows.RemoveAt(0);
                s.Last = row;

                csvLine = string.Join(",", new[] { time, C(mbps), C(s.SecPkts), C(lost), C(reorder), C(fps), C(keys), picture ? "on" : "off",
                                                   C(shown), C(jitter), C(net), C(delay), C(delayMax), C(freezes), C(R(freezeMs, 0)), C(decErr), C(damaged), C(other) });

                // Another stream on the port: an earlier sender (often one whose SSH session the link cut) still sends here.
                if (other > 0)
                    s.Warn = "Packets of another video stream arrive on UDP port " + s.Port + " (" + s.Other + " so far): an earlier sender still sends to this PC. " +
                             "They are left out of the picture and the counters.";
                else if (s.Warn != null && s.Warn.StartsWith("Packets of another")) s.Warn = null;
                // Nothing arrives although the sender runs: say why that usually is.
                if (s.Warn == null && s.SenderStarted && s.Rtp.Received == 0 && now - s.SenderStartedAt > 5)
                    s.Warn = "The Jetson sends to " + (Json.Str(s.Params, "pcIp") ?? "this PC") + ", but nothing arrives on UDP port " + s.Port +
                             ". Check that the link of the active profile is up (Network page), and the firewall rule for the port.";
                else if (s.Warn != null && s.Warn.StartsWith("The Jetson sends to") && s.Rtp.Received > 0) s.Warn = null;

                s.LostPrev = s.Rtp.Lost; s.ReorderPrev = s.Rtp.Reordered; s.FramesPrev = s.Frames; s.KeysPrev = s.Keys; s.ShownPrev = s.Shown;
                s.FreezesPrev = s.Freezes; s.FreezeSecPrev = s.FreezeSec; s.DecErrPrev = s.DecErr; s.DamagedPrev = s.Ts.Damaged; s.OtherPrev = s.Other;
                s.Bytes += s.SecBytes; s.SecBytes = 0; s.SecPkts = 0;
                s.DelaySum = 0; s.DelayN = 0; s.DelayMax = 0; s.NetSum = 0; s.NetN = 0;
                try { if (s.Csv != null) { s.Csv.Write(csvLine + "\n"); s.Csv.Flush(); } } catch { }
            }
            var ev = new Dictionary<string, object>();
            ev["type"] = "video";
            ev["ev"] = "sec";
            ev["id"] = s.Id;
            ev["warn"] = s.Warn;
            ev["s"] = row;
            Hub.Broadcast(ev);
        }

        // ------------------------------------------------------------ the CSV (as pc_video_rx.py --csv writes it)
        static string C(object v)
        {
            if (v == null) return "";
            if (v is double || v is float) return Convert.ToDouble(v, Inv).ToString("0.000", Inv);
            return Convert.ToString(v, Inv).Replace(",", ";").Replace("\n", " ");
        }

        static void OpenCsv(Session s)
        {
            try
            {
                Directory.CreateDirectory(LogDir);
                s.CsvName = "pc_rx_" + s.Started.ToString("yyyy-MM-dd_HHmmss") + ".csv";
                s.Csv = new StreamWriter(Path.Combine(LogDir, s.CsvName), false, new UTF8Encoding(false));
                s.Csv.Write("# side,pc_rx\n# started," + s.Started.ToString("yyyy-MM-dd HH:mm:ss") + "\n");
                Summary(s, "file", s.File);
                Summary(s, "mode", s.Mode);
                if (s.Mode == "encode")
                {
                    Summary(s, "codec", s.Codec);
                    Summary(s, "bitrate", s.Bitrate);
                    Summary(s, "size", s.Scale == "" ? "as in the file" : s.Scale);
                    Summary(s, "frame_rate", s.Rate > 0 ? (object)s.Rate : "as in the file");
                    Summary(s, "keyframe_every_s", s.Gop);
                }
                if (s.Dscp >= 0) Summary(s, "dscp", s.Dscp);
                Summary(s, "packet_bytes", 12 + 188 * s.TsPerPacket);
                Summary(s, "pace_kbps", s.PaceKbps > 0 ? (object)s.PaceKbps : "off");
                Summary(s, "original", Json.Str(s.Params, "original") == "sent" ? "as sent" : "file");
                Summary(s, "jitter_buffer_ms", s.JitterMs);
                s.Csv.Write("time,in_mbps,pkt_s,lost,reorder,fps,keyframes,video,shown_fps,jitter_ms,net_ms,delay_ms,delay_max_ms,freezes,freeze_ms,dec_err,damaged,other_stream\n");
                s.Csv.Flush();
                foreach (var old in new DirectoryInfo(LogDir).GetFiles("pc_rx_*.csv").OrderByDescending(f => f.Name).Skip(200)) old.Delete();
            }
            catch (Exception e) { Log.Write("video csv: " + e.Message); s.Csv = null; }
        }

        static void Summary(Session s, string key, object value)
        {
            if (s.Csv != null) s.Csv.Write("# " + key + "," + C(value) + "\n");
        }

        static void CloseCsv(Session s, double now)
        {
            if (s.Csv == null) return;
            try
            {
                s.Rtp.ExpireOld(now + s.Rtp.Expire + 1);
                long bytes = s.Bytes + s.SecBytes, expected = s.Rtp.Received + s.Rtp.Lost;
                double dur = (DateTime.Now - s.Started).TotalSeconds;
                Summary(s, "duration_s", (long)Math.Round(dur));
                Summary(s, "packets", s.Rtp.Received);
                Summary(s, "mb", bytes / 1e6);
                Summary(s, "avg_mbps", s.FirstPacketAt > 0 ? bytes * 8 / 1e6 / Math.Max(now - s.FirstPacketAt, 1) : 0.0);
                Summary(s, "lost", s.Rtp.Lost);
                Summary(s, "lost_pct", expected > 0 ? 100.0 * s.Rtp.Lost / expected : 0.0);
                Summary(s, "reordered", s.Rtp.Reordered);
                Summary(s, "max_delay_ms", s.Rtp.MaxDelay * 1000);
                Summary(s, "late", s.Rtp.Late);
                Summary(s, "duplicates", s.Rtp.Duplicates);
                Summary(s, "restarts", s.Rtp.Restarts);
                Summary(s, "frames", s.Frames);
                Summary(s, "keyframes", s.Keys);
                Summary(s, "avg_fps", s.FpsN > 0 ? (object)(s.FpsSum / s.FpsN) : null);
                Summary(s, "frames_shown", s.Shown);
                Summary(s, "avg_jitter_ms", s.JitterN > 0 ? (object)(s.JitterSum / s.JitterN * 1000) : null);
                Summary(s, "max_jitter_ms", s.JitterN > 0 ? (object)(s.JitterMax * 1000) : null);
                Summary(s, "avg_end_to_end_ms", s.DelayNAll > 0 ? (object)(s.DelaySumAll / s.DelayNAll * 1000) : null);
                Summary(s, "max_end_to_end_ms", s.DelayNAll > 0 ? (object)(s.DelayMaxAll * 1000) : null);
                Summary(s, "freezes", s.Freezes);
                Summary(s, "freeze_ms", Math.Round(s.FreezeSec * 1000));
                Summary(s, "decode_errors", s.DecErr);
                Summary(s, "damaged", s.Ts.Damaged);
                Summary(s, "damaged_bad_size", s.Ts.BadSize);
                Summary(s, "damaged_ts_sync", s.Ts.BadSync);
                Summary(s, "damaged_ts_continuity", s.Ts.CcErrors);
                Summary(s, "other_stream_packets", s.Other);
                if (s.PaceKbps > 0) Summary(s, "pace_drop", s.PaceDrop);
                if (s.Error != null) Summary(s, "error", s.Error);
                s.Csv.Close();
            }
            catch (Exception e) { Log.Write("video csv: " + e.Message); }
            s.Csv = null;
        }

        // ------------------------------------------------------------ stop
        public static void Stop()
        {
            Session s;
            lock (gate) s = cur;
            if (s == null || s.Ended) return;
            s.StopAsked = true;
            lock (s.M) { if (s.Phase != "ended") s.Phase = "stopping"; }
            Push(s);
            // Still preparing (ssh / scp): end that step; the starting thread then finishes the session itself.
            Process h = s.Helper;
            if (s.Sender == null && h != null) { try { if (!h.HasExited) Jobs.KillTree(h.Id); } catch { } }
            if (!s.Beginning) Finish(s);
        }

        // Ends everything of the session, once. Safe from any thread but the receiver's.
        static void Finish(Session s)
        {
            lock (s.M)
            {
                if (s.Finishing) return;
                s.Finishing = true;
                if (s.Phase != "ended") s.Phase = "stopping";
            }
            Push(s);
            Process p = s.Sender;
            if (p != null)
            {
                try
                {
                    if (!p.HasExited)
                    {
                        // "q": the sender stops, writes its summary and ends; the pipe closing does the same.
                        try { byte[] q = Encoding.ASCII.GetBytes("q\n"); p.StandardInput.BaseStream.Write(q, 0, q.Length); p.StandardInput.BaseStream.Flush(); } catch { }
                        try { p.StandardInput.Close(); } catch { }
                        if (!p.WaitForExit(4000)) Jobs.KillTree(p.Id);
                    }
                }
                catch { }
            }
            if (s.RxThread != null)
            {
                Thread.Sleep(150);                           // what the sender sent last is still on its way
                s.RxStop = true;
                s.RxThread.Join(2500);
            }
            double now = Now();
            lock (s.M)
            {
                if (s.Rtp != null) CloseCsv(s, now);
            }
            try { if (s.Rx != null) s.Rx.Close(); } catch { }
            try { if (s.Fwd != null) s.Fwd.Close(); } catch { }
            try { if (s.Ffmpeg != null && !s.Ffmpeg.HasExited) s.Ffmpeg.Kill(); } catch { }
            lock (s.M)
            {
                s.Phase = "ended";
                s.Ended = true;
                foreach (string k in s.Steps.Keys.ToList()) if ((string)s.Steps[k] == "active") s.Steps[k] = s.Error != null ? "fail" : "pending";
                System.Threading.Monitor.PulseAll(s.M);
            }
            Log.Write("video " + s.Id + " ended" + (s.Error != null ? ": " + s.Error : ""));
            Push(s);
            var ev = new Dictionary<string, object>();
            ev["type"] = "history";
            Hub.Broadcast(ev);
        }
    }
}
