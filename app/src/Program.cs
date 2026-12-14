// Traffic Generator: one window for the whole PC <-> Jetson workflow.
// A small local web server (127.0.0.1) serves the interface, which opens in its own Edge window
// (--app). The work itself is done by the existing scripts, run with TG_GUI=1 (see Jobs.cs).
//
// It normally runs from TrafficGenerator.bat: app\TrafficGenerator.ps1 compiles these sources in memory
// with PowerShell's Add-Type and calls Launcher.Run. app\build.bat can also build TrafficGenerator.exe,
// for PCs where IT has signed or allowed it. Arguments (both ways):
//
//   (none)                normal: opens the window
//   --no-window --port N  only the server (tests)
//   --web <dir>           serve the interface from <dir> instead of the EXE's resources
//   --root <dir>          the "Traffic generator" folder
using System;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Threading;
using System.Windows.Forms;
using Microsoft.Win32;

namespace TrafficGenerator
{
    static class Log
    {
        static readonly object gate = new object();
        public static void Write(string msg)
        {
            try
            {
                lock (gate)
                {
                    string f = Path.Combine(App.DataDir, "app.log");
                    if (File.Exists(f) && new FileInfo(f).Length > 2 * 1024 * 1024) File.Delete(f);
                    File.AppendAllText(f, DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss ") + msg + "\r\n", Encoding.UTF8);
                }
            }
            catch { }
        }
    }

    // The entry point for app\TrafficGenerator.ps1.
    public static class Launcher
    {
        public static int Run(string[] args) { return App.Main(args); }
    }

    static class App
    {
        public static string Root;        // the "Traffic generator" folder
        public static string WindowsDir;  // iperf_web\windows
        public static string DataDir;     // %LOCALAPPDATA%\TrafficGenerator
        public static string WebDir;      // --web (development), else null
        public static string Version = "?";
        public static int Port;
        static readonly ManualResetEvent quit = new ManualResetEvent(false);

        public static void Quit() { quit.Set(); }

        static string FindRoot(string start)
        {
            string d = start;
            for (int i = 0; i < 4 && d != null; i++)
            {
                if (File.Exists(Path.Combine(d, @"iperf_web\windows\setup_network.ps1"))) return d;
                d = Path.GetDirectoryName(d);
            }
            return null;
        }

        [STAThread]
        internal static int Main(string[] args)
        {
            bool noWindow = false;
            int port = 0;
            string root = null, dataDir = null;
            for (int i = 0; i < args.Length; i++)
            {
                if (args[i] == "--no-window") noWindow = true;
                else if (args[i] == "--port" && i + 1 < args.Length) int.TryParse(args[++i], out port);
                else if (args[i] == "--root" && i + 1 < args.Length) root = args[++i];
                else if (args[i] == "--web" && i + 1 < args.Length) WebDir = Path.GetFullPath(args[++i]);
                else if (args[i] == "--record-url" && i + 1 < args.Length) Recorder.Override = args[++i];
                else if (args[i] == "--export-to" && i + 1 < args.Length) Export.TestPath = args[++i];
                else if (args[i] == "--video-sender" && i + 1 < args.Length) Video.SenderOverride = args[++i];   // tests: instead of the Jetson's sender over SSH
                else if (args[i] == "--link-check-cmd" && i + 1 < args.Length) LinkCheck.Cmd = args[++i];       // tests: instead of the Jetson's udp_check.py over SSH
                else if (args[i] == "--data" && i + 1 < args.Length) dataDir = Path.GetFullPath(args[++i]);   // tests: history, logs
            }

            DataDir = dataDir ?? Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "TrafficGenerator");
            Directory.CreateDirectory(DataDir);
            string exeDir = Path.GetDirectoryName(Process.GetCurrentProcess().MainModule.FileName);
            Root = root != null ? FindRoot(Path.GetFullPath(root)) : FindRoot(exeDir);
            if (Root == null)
            {
                MessageBox.Show("Traffic Generator has to be in the \"Traffic generator\" folder (next to iperf_web, video_stream and deploy).",
                                "Traffic Generator", MessageBoxButtons.OK, MessageBoxIcon.Error);
                return 1;
            }
            WindowsDir = Path.Combine(Root, @"iperf_web\windows");
            try { Version = File.ReadAllLines(Path.Combine(Root, "VERSION"))[0].Trim(); } catch { }

            // One instance per folder: a second start only opens the window of the first one.
            string portFile = Path.Combine(DataDir, "port.txt");
            bool created;
            var mutex = new Mutex(true, "TrafficGenerator_" + Root.ToLowerInvariant().GetHashCode().ToString("x"), out created);
            if (!created && !noWindow)
            {
                int other;
                if (File.Exists(portFile) && int.TryParse(File.ReadAllText(portFile).Trim(), out other)) OpenWindow(other);
                return 0;
            }

            var server = new HttpServer(Api.Handle);
            try { server.Start(port); }
            catch (Exception e)
            {
                MessageBox.Show("Could not start the local server: " + e.Message, "Traffic Generator", MessageBoxButtons.OK, MessageBoxIcon.Error);
                return 1;
            }
            Port = server.Port;
            if (!noWindow) File.WriteAllText(portFile, Port.ToString());
            Log.Write("started " + Version + " on port " + Port + ", root " + Root);
            Hub.StartKeepAlive();
            Monitor.Start();
            Traffic.Start();
            Recorder.Start();

            if (noWindow)
            {
                quit.WaitOne();
            }
            else
            {
                OpenWindow(Port);
                // The window holds an event stream open. When it has been closed for 10 s (90 s at start),
                // the app ends - but never in the middle of a script (e.g. while it changes the network).
                DateTime startedAt = DateTime.UtcNow;
                while (!quit.WaitOne(1000))
                {
                    bool gone = Hub.EverConnected
                        ? Hub.Count == 0 && (DateTime.UtcNow - Hub.LastClientSeen).TotalSeconds > 10
                        : (DateTime.UtcNow - startedAt).TotalSeconds > 90;
                    if (gone && !Jobs.IsRunning) break;      // a video session ends with the app: nobody is watching it
                }
            }

            Log.Write("exiting");
            try { Video.Stop(); } catch (Exception e) { Log.Write("video stop: " + e.Message); }
            try { LinkCheck.Stop(); } catch (Exception e) { Log.Write("link check stop: " + e.Message); }
            IperfServer.Stop();
            if (Jobs.IsRunning) Jobs.Cancel();
            GC.KeepAlive(mutex);
            return 0;
        }

        static string FindEdge()
        {
            string[] keys = {
                @"HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\msedge.exe",
                @"HKEY_CURRENT_USER\SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\msedge.exe" };
            foreach (string k in keys)
            {
                try
                {
                    string p = Registry.GetValue(k, "", null) as string;
                    if (!string.IsNullOrEmpty(p) && File.Exists(p)) return p;
                }
                catch { }
            }
            foreach (Environment.SpecialFolder f in new[] { Environment.SpecialFolder.ProgramFilesX86, Environment.SpecialFolder.ProgramFiles })
            {
                string p = Path.Combine(Environment.GetFolderPath(f), @"Microsoft\Edge\Application\msedge.exe");
                if (File.Exists(p)) return p;
            }
            return null;
        }

        // Opens an address in the browser. ShellExecute runs on an STA thread (from the server's pool
        // threads it can do nothing, silently); when it fails, Edge opens it in a new window.
        // Returns null, or the error.
        public static string OpenUrl(string url)
        {
            string err = null;
            var t = new Thread(delegate ()
            {
                try
                {
                    var psi = new ProcessStartInfo(url);
                    psi.UseShellExecute = true;
                    Process.Start(psi);
                    Log.Write("opened " + url + " in the default browser");
                }
                catch (Exception e)
                {
                    Log.Write("open " + url + ": " + e.Message);
                    try
                    {
                        string edge = FindEdge();
                        if (edge == null) throw new Exception("no default browser and no Edge");
                        Process.Start(edge, "--new-window " + url);
                        Log.Write("opened " + url + " in Edge");
                    }
                    catch (Exception e2) { err = e2.Message; Log.Write("open " + url + " in Edge: " + e2.Message); }
                }
            });
            t.SetApartmentState(ApartmentState.STA);
            t.IsBackground = true;
            t.Start();
            if (!t.Join(15000)) err = "the browser did not start";
            return err;
        }

        public static void OpenWindow(int port)
        {
            string url = "http://127.0.0.1:" + port + "/";
            string edge = FindEdge();
            try
            {
                if (edge != null)
                {
                    string profile = Path.Combine(DataDir, "window");
                    Process.Start(edge, "--app=" + url + " --user-data-dir=\"" + profile + "\" --window-size=1480,940 " +
                                        "--no-first-run --no-default-browser-check --disable-features=Translate,msEdgeSidebarV2");
                    return;
                }
            }
            catch (Exception e) { Log.Write("edge: " + e.Message); }
            try { Process.Start(url); } catch (Exception e) { Log.Write("browser: " + e.Message); }
        }
    }
}
