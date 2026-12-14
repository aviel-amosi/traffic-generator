// Runs the existing PowerShell scripts (setup_network, start_server, deploy_jetson) with TG_GUI=1 and
// streams their output to the window. One script at a time. The scripts' "##TG {json}" lines become
// events; other lines become plain log lines. Questions are answered through the script's stdin.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Threading;

namespace TrafficGenerator
{
    class Job
    {
        public int Id;
        public string Kind;
        public string Title;
        public Process P;
        public readonly List<object> Events = new List<object>();
        public bool Running;
        public int ExitCode;
        public DateTime Started;
        public Action<Job> OnEnd;

        public Dictionary<string, object> Info(bool withEvents)
        {
            var d = new Dictionary<string, object>();
            d["id"] = Id;
            d["kind"] = Kind;
            d["title"] = Title;
            d["running"] = Running;
            d["exitCode"] = ExitCode;
            d["started"] = Started.ToString("o");
            if (withEvents) lock (Events) d["events"] = Events.ToArray();
            return d;
        }
    }

    static class Jobs
    {
        static readonly object gate = new object();
        static int nextId;
        public static Job Current;

        // The Jetson's sudo password: memory only, given to the script as TG_SUDO. Never written anywhere.
        static string sudo;
        public static bool HasSudo { get { return !string.IsNullOrEmpty(sudo); } }

        public static void SetSudo(string pw)
        {
            sudo = string.IsNullOrEmpty(pw) ? null : pw;
            var d = new Dictionary<string, object>();
            d["type"] = "sudo";
            d["set"] = HasSudo;
            Hub.Broadcast(d);
        }

        public static bool IsRunning { get { lock (gate) return Current != null && Current.Running; } }

        public static string PowerShellPath
        {
            get
            {
                string p = Path.Combine(Environment.SystemDirectory, @"WindowsPowerShell\v1.0\powershell.exe");
                return File.Exists(p) ? p : "powershell.exe";
            }
        }

        // Returns null and sets error when another script is still running.
        public static Job Start(string kind, string title, string script, string args, Action<Job> onEnd, out string error)
        {
            error = null;
            lock (gate)
            {
                if (Current != null && Current.Running) { error = "'" + Current.Title + "' is still running."; return null; }
                if (!File.Exists(script)) { error = "Missing " + script; return null; }
                var psi = new ProcessStartInfo(PowerShellPath,
                    "-NoProfile -ExecutionPolicy Bypass -File \"" + script + "\" " + args);
                psi.WorkingDirectory = Path.GetDirectoryName(script);
                psi.UseShellExecute = false;
                psi.CreateNoWindow = true;
                psi.RedirectStandardInput = true;
                psi.RedirectStandardOutput = true;
                psi.RedirectStandardError = true;
                psi.StandardOutputEncoding = new UTF8Encoding(false);
                psi.StandardErrorEncoding = new UTF8Encoding(false);
                psi.EnvironmentVariables["TG_GUI"] = "1";
                if (HasSudo) psi.EnvironmentVariables["TG_SUDO"] = sudo;
                else psi.EnvironmentVariables.Remove("TG_SUDO");

                var job = new Job { Id = ++nextId, Kind = kind, Title = title, Started = DateTime.Now, Running = true, OnEnd = onEnd };
                job.P = Process.Start(psi);
                Current = job;
                Log.Write("job " + job.Id + " " + kind + ": " + script + " " + args);

                var start = new Dictionary<string, object>();
                start["type"] = "job_start";
                start["job"] = job.Info(false);
                Hub.Broadcast(start);

                var outT = new Thread(delegate () { Pump(job, job.P.StandardOutput, false); });
                var errT = new Thread(delegate () { Pump(job, job.P.StandardError, true); });
                outT.IsBackground = errT.IsBackground = true;
                outT.Start();
                errT.Start();
                var waitT = new Thread(delegate ()
                {
                    outT.Join();
                    errT.Join();
                    job.P.WaitForExit();
                    job.ExitCode = job.P.ExitCode;
                    job.Running = false;
                    Log.Write("job " + job.Id + " ended, exit code " + job.ExitCode);
                    var end = new Dictionary<string, object>();
                    end["type"] = "job_end";
                    end["job"] = job.Info(false);
                    Hub.Broadcast(end);
                    if (job.OnEnd != null)
                    {
                        try { job.OnEnd(job); } catch (Exception e) { Log.Write("job end: " + e); }
                    }
                });
                waitT.IsBackground = true;
                waitT.Start();
                return job;
            }
        }

        static void Pump(Job job, StreamReader r, bool isErr)
        {
            string line;
            while ((line = r.ReadLine()) != null)
            {
                Dictionary<string, object> ev = null;
                if (!isErr && line.StartsWith("##TG ")) ev = Json.ParseObject(line.Substring(5));
                if (ev == null)
                {
                    ev = new Dictionary<string, object>();
                    ev["type"] = "log";
                    ev["c"] = isErr ? "Red" : "Gray";
                    ev["t"] = line.TrimEnd();
                }
                if (Json.Str(ev, "type") == "sudo_failed") SetSudo(null);
                lock (job.Events) { if (job.Events.Count < 20000) job.Events.Add(ev); }
                var d = new Dictionary<string, object>();
                d["type"] = "job";
                d["job"] = job.Id;
                d["kind"] = job.Kind;
                d["ev"] = ev;
                Hub.Broadcast(d);
            }
        }

        // One line to the script's stdin (an answer to its question). Written as raw UTF-8 + "\n".
        public static bool Input(string text)
        {
            Job j;
            lock (gate) j = Current;
            if (j == null || !j.Running) return false;
            try
            {
                byte[] b = new UTF8Encoding(false).GetBytes((text ?? "") + "\n");
                Stream s = j.P.StandardInput.BaseStream;
                s.Write(b, 0, b.Length);
                s.Flush();
                return true;
            }
            catch { return false; }
        }

        public static void Cancel()
        {
            Job j;
            lock (gate) j = Current;
            if (j == null || !j.Running) return;
            Log.Write("job " + j.Id + " cancelled");
            KillTree(j.P.Id);
        }

        public static void KillTree(int pid)
        {
            try
            {
                var psi = new ProcessStartInfo("taskkill.exe", "/PID " + pid + " /T /F");
                psi.UseShellExecute = false;
                psi.CreateNoWindow = true;
                psi.RedirectStandardOutput = true;
                psi.RedirectStandardError = true;
                Process k = Process.Start(psi);
                k.WaitForExit(5000);
            }
            catch (Exception e) { Log.Write("taskkill: " + e.Message); }
        }
    }
}
