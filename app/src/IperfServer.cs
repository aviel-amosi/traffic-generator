// The iperf3 server on this PC (iperf3.exe -s -p 5201 -f m), like start_server.bat runs it.
// iperf3 3.1.3 buffers its output on a pipe, so it writes to a log file (--logfile), which is followed.
//
// Windows does not end a child process with its parent, so iperf3 is put in a job object that ends it
// when the app ends in any way (closed, killed, crashed). Its pid is also kept in iperf3_server.pid:
// if an older copy of ours still holds the port anyway, Start ends it instead of failing.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Net.NetworkInformation;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;

namespace TrafficGenerator
{
    // A job that ends its processes when its last handle closes - which Windows does when the app ends.
    static class KillOnExitJob
    {
        [StructLayout(LayoutKind.Sequential)]
        struct BasicLimits
        {
            public long PerProcessUserTimeLimit, PerJobUserTimeLimit;
            public uint LimitFlags;
            public UIntPtr MinimumWorkingSetSize, MaximumWorkingSetSize;
            public uint ActiveProcessLimit;
            public UIntPtr Affinity;
            public uint PriorityClass, SchedulingClass;
        }

        [StructLayout(LayoutKind.Sequential)]
        struct IoCounters { public ulong a, b, c, d, e, f; }

        [StructLayout(LayoutKind.Sequential)]
        struct ExtendedLimits
        {
            public BasicLimits Basic;
            public IoCounters Io;
            public UIntPtr ProcessMemoryLimit, JobMemoryLimit, PeakProcessMemoryUsed, PeakJobMemoryUsed;
        }

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode)]
        static extern IntPtr CreateJobObject(IntPtr attributes, string name);
        [DllImport("kernel32.dll", SetLastError = true)]
        static extern bool SetInformationJobObject(IntPtr job, int infoClass, IntPtr info, uint length);
        [DllImport("kernel32.dll", SetLastError = true)]
        static extern bool AssignProcessToJobObject(IntPtr job, IntPtr process);

        const int ExtendedLimitInformation = 9;
        const uint KillOnJobClose = 0x2000;
        static IntPtr job;   // never closed: Windows closes it when the app ends

        // null when done, otherwise why not (iperf3 then only ends with Stop).
        public static string Add(Process p)
        {
            try
            {
                if (job == IntPtr.Zero)
                {
                    IntPtr j = CreateJobObject(IntPtr.Zero, null);
                    if (j == IntPtr.Zero) return "CreateJobObject failed (" + Marshal.GetLastWin32Error() + ")";
                    var info = new ExtendedLimits();
                    info.Basic.LimitFlags = KillOnJobClose;
                    int size = Marshal.SizeOf(typeof(ExtendedLimits));
                    IntPtr ptr = Marshal.AllocHGlobal(size);
                    try
                    {
                        Marshal.StructureToPtr(info, ptr, false);
                        if (!SetInformationJobObject(j, ExtendedLimitInformation, ptr, (uint)size))
                            return "SetInformationJobObject failed (" + Marshal.GetLastWin32Error() + ")";
                    }
                    finally { Marshal.FreeHGlobal(ptr); }
                    job = j;
                }
                if (!AssignProcessToJobObject(job, p.Handle)) return "AssignProcessToJobObject failed (" + Marshal.GetLastWin32Error() + ")";
                return null;
            }
            catch (Exception e) { return e.Message; }
        }
    }

    static class IperfServer
    {
        public const int Port = 5201;
        static readonly object gate = new object();
        static Process proc;
        static readonly List<string> lines = new List<string>();
        static string logFile;
        public static DateTime StartedAt;

        static string PidFile { get { return Path.Combine(App.DataDir, "iperf3_server.pid"); } }

        // An iperf3 server this app started earlier and did not stop (e.g. an older version, or one
        // whose app was killed before the job object): ended, so the port is free again.
        static void EndOurOldServer()
        {
            try
            {
                if (!File.Exists(PidFile)) return;
                string[] f = File.ReadAllLines(PidFile);
                int pid; long started;
                if (f.Length >= 2 && int.TryParse(f[0], out pid) && long.TryParse(f[1], out started))
                {
                    Process old = null;
                    try { old = Process.GetProcessById(pid); } catch { }
                    // The same pid and start time: still our iperf3, not a new process that got the pid.
                    if (old != null && !old.HasExited &&
                        string.Equals(old.ProcessName, "iperf3", StringComparison.OrdinalIgnoreCase) &&
                        Math.Abs(old.StartTime.ToUniversalTime().Ticks - started) < TimeSpan.TicksPerSecond)
                    {
                        old.Kill();
                        old.WaitForExit(3000);
                        Log.Write("ended an iperf3 server left from an earlier run, pid " + pid);
                        for (int i = 0; i < 20 && PortInUse(); i++) Thread.Sleep(100);
                    }
                }
                File.Delete(PidFile);
            }
            catch (Exception e) { Log.Write("old iperf3 server: " + e.Message); }
        }

        public static bool Running { get { lock (gate) return proc != null && !proc.HasExited; } }

        public static bool PortInUse()
        {
            try { return IPGlobalProperties.GetIPGlobalProperties().GetActiveTcpListeners().Any(e => e.Port == Port); }
            catch { return false; }
        }

        public static string[] Lines { get { lock (lines) return lines.ToArray(); } }

        // Every line ever added (the buffer keeps the newest 400): the recorder takes a test's lines by it.
        static int total;
        public static int Total { get { lock (lines) return total; } }
        public static string[] LinesSince(int from)
        {
            lock (lines)
            {
                int skip = Math.Max(0, lines.Count - (total - from));
                return lines.Skip(skip).ToArray();
            }
        }

        static void Add(string line)
        {
            lock (lines) { lines.Add(line); total++; if (lines.Count > 400) lines.RemoveAt(0); }
            var d = new Dictionary<string, object>();
            d["type"] = "iperf";
            d["t"] = line;
            Hub.Broadcast(d);
        }

        static void State()
        {
            var d = new Dictionary<string, object>();
            d["type"] = "iperf_state";
            d["running"] = Running;
            d["port"] = Port;
            Hub.Broadcast(d);
        }

        // null when started, otherwise why not.
        public static string Start()
        {
            lock (gate)
            {
                if (proc != null && !proc.HasExited) return null;
                if (PortInUse()) EndOurOldServer();
                if (PortInUse()) return "Port " + Port + " is already in use on this PC (another iperf3 server, e.g. start_server.bat?). Close it first.";
                string exe = Path.Combine(App.WindowsDir, "iperf3.exe");
                if (!File.Exists(exe)) return "iperf3.exe was not found in " + App.WindowsDir;
                logFile = Path.Combine(App.DataDir, "iperf3_server.log");
                try { File.WriteAllText(logFile, ""); } catch { }
                var psi = new ProcessStartInfo(exe, "-s -p " + Port + " -f m --logfile \"" + logFile + "\"");
                psi.WorkingDirectory = App.WindowsDir;
                psi.UseShellExecute = false;
                psi.CreateNoWindow = true;
                proc = Process.Start(psi);
                StartedAt = DateTime.Now;
                lock (lines) lines.Clear();
                string jobErr = KillOnExitJob.Add(proc);
                if (jobErr != null) Log.Write("iperf3 server not tied to the app: " + jobErr);
                try { File.WriteAllText(PidFile, proc.Id + "\r\n" + proc.StartTime.ToUniversalTime().Ticks + "\r\n"); } catch { }
                Log.Write("iperf3 server started, pid " + proc.Id);
                Process mine = proc;
                string file = logFile;
                var t = new Thread(delegate () { Follow(mine, file); });
                t.IsBackground = true;
                t.Start();
            }
            State();
            return null;
        }

        static void Follow(Process p, string file)
        {
            long pos = 0;
            string partial = "";
            while (true)
            {
                bool exited = p.HasExited;
                try
                {
                    using (var fs = new FileStream(file, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete))
                    {
                        if (fs.Length < pos) pos = 0;
                        if (fs.Length > pos)
                        {
                            fs.Seek(pos, SeekOrigin.Begin);
                            var buf = new byte[fs.Length - pos];
                            int n = fs.Read(buf, 0, buf.Length);
                            pos += n;
                            string text = partial + Encoding.UTF8.GetString(buf, 0, n);
                            string[] parts = text.Replace("\r", "").Split('\n');
                            for (int i = 0; i < parts.Length - 1; i++) Add(parts[i]);
                            partial = parts[parts.Length - 1];
                        }
                    }
                }
                catch { }
                if (exited)
                {
                    if (partial.Length > 0) Add(partial);
                    Add("iperf3 server stopped (exit code " + SafeExit(p) + ").");
                    State();
                    return;
                }
                Thread.Sleep(250);
            }
        }

        static string SafeExit(Process p) { try { return p.ExitCode.ToString(); } catch { return "?"; } }

        public static void Stop()
        {
            Process p;
            lock (gate) { p = proc; proc = null; }
            if (p == null) return;
            try { if (!p.HasExited) { p.Kill(); p.WaitForExit(3000); } } catch { }
            try { File.Delete(PidFile); } catch { }
            Log.Write("iperf3 server stopped");
            State();
        }
    }
}
