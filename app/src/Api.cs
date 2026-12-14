// The routes of the local server: the interface's files and the JSON API it calls.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Text;
using System.Text.RegularExpressions;

namespace TrafficGenerator
{
    static class Api
    {
        static Dictionary<string, object> Ok()
        {
            var d = new Dictionary<string, object>();
            d["ok"] = true;
            return d;
        }

        static string Script(string rel) { return Path.Combine(App.Root, rel); }

        public static void Handle(HttpRequest req, HttpResponse res)
        {
            string p = req.Path;
            if (req.Method == "GET" && !p.StartsWith("/api/")) { Static(p, res); return; }

            switch (req.Method + " " + p)
            {
                case "GET /api/events":
                    {
                        var hello = new Dictionary<string, object>(Monitor.Status);
                        hello["type"] = "hello";
                        hello["version"] = App.Version;
                        hello["traffic"] = Traffic.Info();
                        Hub.Serve(res.BeginEventStream(), hello);
                        return;
                    }
                case "GET /api/status":
                    res.Json(Monitor.Status);
                    return;
                case "GET /api/info":
                    {
                        var d = Ok();
                        d["version"] = App.Version;
                        d["root"] = App.Root;
                        d["config"] = Profiles.Load();
                        d["lastRun"] = Profiles.LastRun();
                        d["sudo"] = Jobs.HasSudo;
                        d["iperf"] = Monitor.IperfInfo();
                        d["iperfLines"] = IperfServer.Lines;
                        d["traffic"] = Traffic.Info();
                        d["video"] = Video.State();
                        d["linkcheck"] = LinkCheck.State();
                        Job j = Jobs.Current;
                        d["job"] = j == null ? null : j.Info(true);
                        res.Json(d);
                        return;
                    }

                // ------------------------------------------------ profiles
                case "POST /api/profiles/save":
                    {
                        var b = req.BodyJson;
                        Dictionary<string, object> saved;
                        var err = Profiles.Save(Json.Str(b, "name") ?? "", Json.Obj(Json.Get(b, "values")) ?? new Dictionary<string, object>(), out saved);
                        var d = new Dictionary<string, object>();
                        d["ok"] = err.Count == 0;
                        d["errors"] = err;
                        d["profile"] = saved;
                        d["config"] = Profiles.Load();
                        res.Json(d);
                        return;
                    }

                // ------------------------------------------------ scripts
                case "POST /api/setup":
                    {
                        var b = req.BodyJson;
                        string prof = Json.Str(b, "profile") ?? "";
                        if (!Regex.IsMatch(prof, "^(lan|rf|last)$")) { res.Error(400, "profile must be lan, rf or last"); return; }
                        bool dry = Json.Bool(b, "dryRun");
                        string args = "-Profile " + prof + " -NoPause" + (dry ? " -DryRun" : "");
                        StartJob(res, dry ? "preview" : "setup", dry ? "Preview changes (" + prof.ToUpper() + ")" : "Network setup (" + prof.ToUpper() + ")",
                                 Script(@"iperf_web\windows\setup_network.ps1"), args, null);
                        return;
                    }
                case "POST /api/start":
                    {
                        // Like start_server.bat: prepare the Jetson (iperf_web, Server IP, its browser), then the
                        // iperf3 server here - which starts even when the Jetson part only warned.
                        // -UpdateJetson: iperf_web on the Jetson gets this folder's version when it differs.
                        StartJob(res, "start", "Start server", Script(@"iperf_web\windows\start_server.ps1"), "-NoPcBrowser -UpdateJetson",
                                 delegate (Job j) { StartIperf(); });
                        return;
                    }
                case "POST /api/deploy":
                    {
                        var b = req.BodyJson;
                        string action = Json.Str(b, "action") ?? "deploy";
                        string tool = Json.Str(b, "tool") ?? "all";
                        if (!Regex.IsMatch(tool, "^(all|iperf_web|video_stream)$")) { res.Error(400, "bad tool"); return; }
                        string args = "-NoPause -Tool " + tool;
                        switch (action)
                        {
                            case "status": args += " -Status"; break;
                            case "deploy": break;
                            case "force": args += " -Force"; break;
                            case "rollback": args += " -Rollback"; break;
                            case "restart": args += " -Restart"; break;
                            default: res.Error(400, "bad action"); return;
                        }
                        if (action == "restart" && !Jobs.HasSudo) { res.Error(409, "The Jetson sudo password is needed for a restart."); return; }
                        StartJob(res, "deploy", "Deploy: " + action, Script(@"deploy\deploy_jetson.ps1"), args, null);
                        return;
                    }
                case "POST /api/job/input":
                    {
                        var b = req.BodyJson;
                        if (Json.Bool(b, "remember")) Jobs.SetSudo(Json.Str(b, "text"));
                        if (Jobs.Input(Json.Str(b, "text"))) res.Json(Ok()); else res.Error(409, "No script is waiting for an answer.");
                        return;
                    }
                case "POST /api/job/cancel":
                    Jobs.Cancel();
                    res.Json(Ok());
                    return;

                // ------------------------------------------------ iperf3 server
                case "POST /api/server/start":
                    {
                        string e = StartIperf();
                        if (e == null) res.Json(Ok()); else res.Error(409, e);
                        return;
                    }
                case "POST /api/server/stop":
                    IperfServer.Stop();
                    res.Json(Ok());
                    return;
                case "POST /api/server/restart":
                    {
                        IperfServer.Stop();
                        System.Threading.Thread.Sleep(500);
                        string e = StartIperf();
                        if (e == null) res.Json(Ok()); else res.Error(409, e);
                        return;
                    }

                // ------------------------------------------------ sudo, tools
                case "POST /api/sudo":
                    {
                        var b = req.BodyJson;
                        Jobs.SetSudo(Json.Bool(b, "forget") ? null : Json.Str(b, "password"));
                        var d = Ok();
                        d["set"] = Jobs.HasSudo;
                        res.Json(d);
                        return;
                    }
                case "POST /api/setup_ssh":
                    {
                        string bat = Script(@"video_stream\windows\setup_ssh.bat");
                        if (!File.Exists(bat)) { res.Error(404, "Missing " + bat); return; }
                        var psi = new ProcessStartInfo(bat);
                        psi.UseShellExecute = true;
                        psi.WorkingDirectory = Path.GetDirectoryName(bat);
                        Process.Start(psi);
                        res.Json(Ok());
                        return;
                    }
                case "POST /api/open":
                    {
                        string url = Json.Str(req.BodyJson, "url") ?? "";
                        if (!Regex.IsMatch(url, @"^http://[0-9.]+:\d+/?$")) { res.Error(400, "Only http://<ip>:<port> addresses"); return; }
                        string openErr = App.OpenUrl(url);
                        if (openErr != null) { res.Error(500, "Could not open the browser: " + openErr); return; }
                        res.Json(Ok());
                        return;
                    }
                case "POST /api/open_folder":
                    {
                        string which = Json.Str(req.BodyJson, "which") ?? "";
                        string dir = which == "logs" ? Path.Combine(App.WindowsDir, "logs") : which == "videos" ? Video.FilesDir : App.Root;
                        if (Directory.Exists(dir)) Process.Start("explorer.exe", "\"" + dir + "\"");
                        res.Json(Ok());
                        return;
                    }
                case "POST /api/quit":
                    res.Json(Ok());
                    App.Quit();
                    return;

                // ------------------------------------------------ video: the Jetson sends a file to this PC
                case "GET /api/video/files":
                    res.Json(Video.Files());
                    return;
                case "GET /api/video/state":
                    res.Json(Video.State());
                    return;
                case "POST /api/video/start":
                    {
                        int code;
                        string e = Video.Start(req.BodyJson, out code);
                        if (e != null) { res.Error(code, e); return; }
                        res.Json(Video.State());
                        return;
                    }
                case "POST /api/video/stop":
                    {
                        // Stopping waits for the sender's summary: not on this request's time.
                        var t = new System.Threading.Thread(delegate () { try { Video.Stop(); } catch (Exception e) { Log.Write("video stop: " + e); } });
                        t.IsBackground = true;
                        t.Start();
                        res.Json(Ok());
                        return;
                    }
                case "GET /api/linkcheck/state":
                    res.Json(LinkCheck.State());
                    return;
                case "POST /api/linkcheck/start":
                    {
                        int code;
                        string e = LinkCheck.Start(req.BodyJson, out code);
                        if (e != null) { res.Error(code, e); return; }
                        res.Json(LinkCheck.State());
                        return;
                    }
                case "POST /api/linkcheck/stop":
                    LinkCheck.Stop();
                    res.Json(Ok());
                    return;
                case "GET /api/video/stream":
                    Video.ServeStream(res);
                    return;
                case "GET /api/video/source":
                    {
                        // Only a video file of the folder, by its name; or a copy as the Jetson sent it, by its key.
                        string sent = req.Param("sent");
                        string path = sent != null ? Video.SentPath(sent) : Video.SourcePath(req.Param("name"));
                        if (path == null) { res.Error(404, "No such video file"); return; }
                        string range;
                        req.Headers.TryGetValue("Range", out range);
                        res.SendFile(path, Video.ContentType(path), range);
                        return;
                    }

                // ------------------------------------------------ history
                case "GET /api/history":
                    {
                        var d = Ok();
                        var list = new List<object>();
                        string dir = Path.Combine(App.WindowsDir, "logs");
                        if (Directory.Exists(dir))
                        {
                            foreach (var f in new DirectoryInfo(dir).GetFiles("setup_network_*.log").OrderByDescending(x => x.Name).Take(50))
                            {
                                var e = new Dictionary<string, object>();
                                e["name"] = f.Name;
                                e["time"] = f.LastWriteTime.ToString("yyyy-MM-dd HH:mm");
                                e["size"] = f.Length;
                                e["summary"] = Summary(f.FullName);
                                list.Add(e);
                            }
                        }
                        d["logs"] = list;
                        d["lastRun"] = Profiles.LastRun();
                        // Every kind: network setups, iperf tests, video sessions (newest first).
                        d["items"] = Export.Items();
                        d["jetsonNote"] = Export.JetsonNote;
                        Export.FetchJetsonSoon();
                        res.Json(d);
                        return;
                    }
                case "GET /api/log":
                    {
                        string name = req.Param("name") ?? "";
                        if (!Regex.IsMatch(name, @"^[A-Za-z0-9_.-]+$") || Export.Resolve(name) == null)
                        {
                            res.Error(Regex.IsMatch(name, @"^(setup_network|iperf|pc_rx|jetson_rx|jetson_tx)_[A-Za-z0-9_.-]+$") ? 404 : 400, "bad name or not found");
                            return;
                        }
                        res.Text(200, Export.Text(name));
                        return;
                    }
                case "POST /api/export":
                    {
                        try
                        {
                            string path = Export.Run(req.BodyJson);
                            var d = Ok();
                            d["cancelled"] = path == null;
                            d["path"] = path;
                            res.Json(d);
                        }
                        catch (ArgumentException e) { res.Error(400, e.Message); }
                        catch (Exception e) { Log.Write("export: " + e); res.Error(500, "Export failed: " + e.Message); }
                        return;
                    }
                case "POST /api/open_path":
                    {
                        // Only a file this app exported: open it, or show it in its folder.
                        var b = req.BodyJson;
                        string path = Json.Str(b, "path");
                        if (!Export.WasExported(path) || !File.Exists(path)) { res.Error(404, "Not an exported file"); return; }
                        if (Json.Bool(b, "folder")) Process.Start("explorer.exe", "/select,\"" + path + "\"");
                        else
                        {
                            string err = App.OpenUrl(path);
                            if (err != null) { res.Error(500, err); return; }
                        }
                        res.Json(Ok());
                        return;
                    }
            }
            res.Error(404, "Not found: " + req.Method + " " + p);
        }

        static string StartIperf()
        {
            string e = IperfServer.Start();
            if (e != null)
            {
                var d = new Dictionary<string, object>();
                d["type"] = "iperf";
                d["t"] = "Not started: " + e;
                d["error"] = true;
                Hub.Broadcast(d);
            }
            return e;
        }

        // The profile and the verdict of one log, from its lines ("Profile: RF - ...", "Result: PASS ...").
        static Dictionary<string, object> Summary(string file)
        {
            var d = new Dictionary<string, object>();
            try
            {
                foreach (string l in File.ReadLines(file))
                {
                    Match m = Regex.Match(l, @"Profile: (\w+) - ");
                    if (m.Success) d["profile"] = m.Groups[1].Value.ToLower();
                    m = Regex.Match(l, @"Result: (PASS|FAIL)");
                    if (m.Success) d["verdict"] = m.Groups[1].Value;
                    if (l.Contains("Dry run: nothing was changed")) d["verdict"] = "DRY RUN";
                    if (l.Contains("Cancelled. Nothing was changed")) d["verdict"] = "CANCELLED";
                }
            }
            catch { }
            return d;
        }

        static void StartJob(HttpResponse res, string kind, string title, string script, string args, Action<Job> onEnd)
        {
            string error;
            Job j = Jobs.Start(kind, title, script, args, onEnd, out error);
            if (j == null) { res.Error(409, error); return; }
            var d = Ok();
            d["job"] = j.Info(false);
            res.Json(d);
        }

        // ------------------------------------------------ the interface's files
        static readonly Dictionary<string, string> types = new Dictionary<string, string>
        {
            { ".html", "text/html; charset=utf-8" }, { ".css", "text/css; charset=utf-8" },
            { ".js", "application/javascript; charset=utf-8" }, { ".svg", "image/svg+xml" },
            { ".png", "image/png" }, { ".ico", "image/x-icon" }, { ".woff2", "font/woff2" }
        };

        static void Static(string path, HttpResponse res)
        {
            if (path == "/") path = "/index.html";
            string name = path.TrimStart('/');
            if (name.Contains("..") || !Regex.IsMatch(name, @"^[A-Za-z0-9_./-]+$")) { res.Error(404, "Not found"); return; }
            byte[] data = null;
            if (App.WebDir != null)
            {
                string f = Path.Combine(App.WebDir, name.Replace('/', '\\'));
                if (File.Exists(f)) data = File.ReadAllBytes(f);
            }
            if (data == null)
            {
                using (Stream s = Assembly.GetExecutingAssembly().GetManifestResourceStream("web/" + name))
                {
                    if (s != null)
                    {
                        var ms = new MemoryStream();
                        s.CopyTo(ms);
                        data = ms.ToArray();
                    }
                }
            }
            if (data == null) { res.Error(404, "Not found"); return; }
            string ext = Path.GetExtension(name).ToLowerInvariant();
            string ct;
            if (!types.TryGetValue(ext, out ct)) ct = "application/octet-stream";
            res.Send(200, ct, data);
        }
    }
}
