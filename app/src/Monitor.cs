// The live link monitor: every few seconds, which parts of the path answer (management link, the
// Jetson's LAN address, the GDT, the Jetson through the radio, the iperf_web page), plus this PC's
// addresses, the iperf3 server and the last setup_network result. Pushed to the window as "status".
using System;
using System.Collections.Generic;
using System.Linq;
using System.Net.NetworkInformation;
using System.Net.Sockets;
using System.Threading;
using System.Threading.Tasks;

namespace TrafficGenerator
{
    static class Monitor
    {
        static Dictionary<string, object> last = new Dictionary<string, object>();
        static readonly object gate = new object();

        public static Dictionary<string, object> Status { get { lock (gate) return last; } }

        public static void Start()
        {
            var t = new Thread(delegate ()
            {
                while (true)
                {
                    try
                    {
                        var s = Compute();
                        lock (gate) last = s;
                        var ev = new Dictionary<string, object>(s);
                        ev["type"] = "status";
                        Hub.Broadcast(ev);
                    }
                    catch (Exception e) { Log.Write("monitor: " + e.Message); }
                    Thread.Sleep(3000);
                }
            });
            t.IsBackground = true;
            t.Start();
        }

        public static bool Ping(string ip, int timeout) { return PingMs(ip, timeout) >= 0; }
        public static bool Tcp(string ip, int port, int timeout) { return TcpMs(ip, port, timeout) >= 0; }

        // Round trip of one ping in ms, or -1 when there is no answer.
        public static long PingMs(string ip, int timeout)
        {
            if (!Profiles.IsIPv4(ip)) return -1;
            try
            {
                using (var p = new Ping())
                {
                    var r = p.Send(ip, timeout);
                    return r.Status == IPStatus.Success ? r.RoundtripTime : -1;
                }
            }
            catch { return -1; }
        }

        // Time to open a TCP connection in ms, or -1. Used where ping does not get through (the modems).
        public static long TcpMs(string ip, int port, int timeout)
        {
            if (!Profiles.IsIPv4(ip)) return -1;
            var sw = System.Diagnostics.Stopwatch.StartNew();
            using (var c = new TcpClient())
            {
                try
                {
                    var ar = c.BeginConnect(ip, port, null, null);
                    bool ok = ar.AsyncWaitHandle.WaitOne(timeout) && c.Connected;
                    if (!ok) return -1;
                    c.EndConnect(ar);
                    return sw.ElapsedMilliseconds;
                }
                catch { return -1; }
            }
        }

        public static List<string> PcAddresses()
        {
            var list = new List<string>();
            try
            {
                foreach (var ni in NetworkInterface.GetAllNetworkInterfaces())
                {
                    if (ni.OperationalStatus != OperationalStatus.Up || ni.NetworkInterfaceType == NetworkInterfaceType.Loopback) continue;
                    foreach (var ua in ni.GetIPProperties().UnicastAddresses)
                    {
                        if (ua.Address.AddressFamily != AddressFamily.InterNetwork) continue;
                        list.Add(ua.Address + "/" + ua.PrefixLength);
                    }
                }
            }
            catch { }
            return list;
        }

        static Dictionary<string, object> Compute()
        {
            var s = new Dictionary<string, object>();
            var cfg = Profiles.Load();
            var lastRun = Profiles.LastRun();
            var profiles = Json.Obj(Json.Get(cfg, "profiles"));
            var mgmt = Json.Obj(Json.Get(cfg, "management"));
            string active = Json.Str(lastRun, "profile");
            if (active == null || Json.Get(profiles, active) == null) active = "lan";
            var prof = Json.Obj(Json.Get(profiles, active));
            var lan = Json.Obj(Json.Get(profiles, "lan"));
            bool rf = Json.Bool(prof, "move_cables");

            string mgmtJetson = Json.Str(mgmt, "jetson") ?? "10.99.0.2";
            string lanJetson = Json.Str(Json.Obj(Json.Get(lan, "jetson")), "ip");
            string gdt = rf ? Profiles.FirstVia(Json.Obj(Json.Get(prof, "pc"))) : "";
            string radio = rf ? (Json.Str(prof, "adt_radio_ip") ?? "") : "";
            string jetsonIp = Json.Str(Json.Obj(Json.Get(prof, "jetson")), "ip");
            string pageHost = rf ? (radio != "" ? radio : jetsonIp) : jetsonIp;

            s["version"] = App.Version;
            s["profile"] = active;
            s["config"] = cfg;
            s["lastRun"] = lastRun;
            s["pcAddresses"] = PcAddresses();
            s["iperf"] = IperfInfo();
            s["sudo"] = Jobs.HasSudo;
            Job j = Jobs.Current;
            s["job"] = j == null ? null : j.Info(false);

            // While a network setup runs, the links change on purpose: keep the last values.
            bool paused = j != null && j.Running && j.Kind == "setup";
            Dictionary<string, object> links;
            if (paused)
            {
                lock (gate) links = Json.Obj(Json.Get(last, "links")) ?? new Dictionary<string, object>();
                links = new Dictionary<string, object>(links);
                links["paused"] = true;
            }
            else
            {
                var tMgmt = Task.Run(() => PingMs(mgmtJetson, 700));
                var tLan = Task.Run(() => PingMs(lanJetson, 700));
                var tGdt = Task.Run(() => rf && gdt != "" ? PingMs(gdt, 1500) : -1);
                // Through the modems ping does not reach the Jetson: TCP to the page or to SSH.
                // The radio can be slow (a test may fill it), so it gets 3 s.
                var tRadio = Task.Run(() =>
                {
                    if (!rf || radio == "") return -1L;
                    long ms = TcpMs(radio, 8080, 3000);
                    return ms >= 0 ? ms : TcpMs(radio, 22, 3000);
                });
                var tWeb = Task.Run(() =>
                {
                    foreach (string h in new[] { pageHost, mgmtJetson })
                        if (Tcp(h, 8080, rf ? 3000 : 800)) return "http://" + h + ":8080";
                    return "";
                });
                Task.WaitAll(tMgmt, tLan, tGdt, tRadio, tWeb);
                links = new Dictionary<string, object>();
                links["mgmt"] = tMgmt.Result >= 0;
                links["lan"] = tLan.Result >= 0;
                links["gdt"] = tGdt.Result >= 0;
                // The page answering on the radio address also proves the radio path.
                links["radio"] = tRadio.Result >= 0 || (rf && radio != "" && tWeb.Result == "http://" + radio + ":8080");
                links["web"] = tWeb.Result != "";
                links["webUrl"] = tWeb.Result;
                links["gdtMs"] = tGdt.Result;
                if (rf) { links["jetsonMs"] = tRadio.Result; links["jetsonBy"] = "tcp"; }
                else if (tLan.Result >= 0) { links["jetsonMs"] = tLan.Result; links["jetsonBy"] = "ping"; }
                else { links["jetsonMs"] = tMgmt.Result; links["jetsonBy"] = "ping-mgmt"; }
                links["paused"] = false;
                // Where SSH reaches the Jetson now (History copies its video files from there).
                links["sshAddr"] = tMgmt.Result >= 0 ? mgmtJetson : tLan.Result >= 0 ? lanJetson : (bool)links["radio"] ? radio : "";
            }
            links["pageHost"] = pageHost;
            s["links"] = links;
            return s;
        }

        public static Dictionary<string, object> IperfInfo()
        {
            var d = new Dictionary<string, object>();
            bool mine = IperfServer.Running;
            d["running"] = mine;
            d["port"] = IperfServer.Port;
            d["external"] = !mine && IperfServer.PortInUse();
            d["since"] = mine ? IperfServer.StartedAt.ToString("o") : null;
            return d;
        }
    }
}
