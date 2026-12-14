// Live traffic on the PC adapter of the active profile (the one that holds the profile's PC address,
// else the management address): received and sent Mb/s once a second, its link speed, and the last
// 60 seconds. Counts all traffic on the adapter (iperf, video, anything). Pushed as "traffic".
using System;
using System.Collections.Generic;
using System.Net.NetworkInformation;
using System.Net.Sockets;
using System.Threading;

namespace TrafficGenerator
{
    static class Traffic
    {
        const int Keep = 60;
        static readonly object gate = new object();
        static readonly List<object> history = new List<object>();
        static string adapter = "";
        static long speedMbps;

        public static Dictionary<string, object> Info()
        {
            var d = new Dictionary<string, object>();
            lock (gate)
            {
                d["adapter"] = adapter;
                d["speed"] = speedMbps;
                d["history"] = history.ToArray();
            }
            return d;
        }

        // The PC address that the active profile puts on the adapter, and the management address.
        static string[] Wanted()
        {
            var cfg = Profiles.Load();
            var lastRun = Profiles.LastRun();
            var profiles = Json.Obj(Json.Get(cfg, "profiles"));
            string active = Json.Str(lastRun, "profile");
            if (active == null || Json.Get(profiles, active) == null) active = "lan";
            var prof = Json.Obj(Json.Get(profiles, active));
            string pcIp = Json.Str(Json.Obj(Json.Get(prof, "pc")), "ip") ?? "";
            string mgmtPc = Json.Str(Json.Obj(Json.Get(cfg, "management")), "pc") ?? "10.99.0.1";
            return new[] { pcIp, mgmtPc };
        }

        static NetworkInterface Find(string[] wanted)
        {
            foreach (string ip in wanted)
            {
                if (ip == "") continue;
                foreach (var ni in NetworkInterface.GetAllNetworkInterfaces())
                {
                    if (ni.OperationalStatus != OperationalStatus.Up) continue;
                    foreach (var ua in ni.GetIPProperties().UnicastAddresses)
                        if (ua.Address.AddressFamily == AddressFamily.InterNetwork && ua.Address.ToString() == ip) return ni;
                }
            }
            return null;
        }

        public static void Start()
        {
            var t = new Thread(delegate ()
            {
                NetworkInterface ni = null;
                string niId = null;
                long lastRx = -1, lastTx = -1;
                var clock = System.Diagnostics.Stopwatch.StartNew();
                double lastT = 0;
                int round = 0;
                while (true)
                {
                    try
                    {
                        if (round++ % 5 == 0)
                        {
                            var found = Find(Wanted());
                            if (found == null || found.Id != niId) { lastRx = lastTx = -1; }
                            ni = found;
                            niId = found == null ? null : found.Id;
                        }
                        double rx = 0, tx = 0;
                        if (ni != null)
                        {
                            var st = ni.GetIPv4Statistics();
                            double now = clock.Elapsed.TotalSeconds;
                            if (lastRx >= 0 && now > lastT)
                            {
                                rx = Math.Max(0, st.BytesReceived - lastRx) * 8 / (now - lastT) / 1e6;
                                tx = Math.Max(0, st.BytesSent - lastTx) * 8 / (now - lastT) / 1e6;
                            }
                            lastRx = st.BytesReceived; lastTx = st.BytesSent; lastT = now;
                        }
                        rx = Math.Round(rx, 3); tx = Math.Round(tx, 3);
                        var ev = new Dictionary<string, object>();
                        lock (gate)
                        {
                            adapter = ni == null ? "" : ni.Name;
                            speedMbps = ni == null ? 0 : ni.Speed / 1000000;
                            history.Add(new object[] { rx, tx });
                            while (history.Count > Keep) history.RemoveAt(0);
                            ev["adapter"] = adapter;
                            ev["speed"] = speedMbps;
                        }
                        ev["type"] = "traffic";
                        ev["rx"] = rx;
                        ev["tx"] = tx;
                        Hub.Broadcast(ev);
                    }
                    catch (Exception e) { Log.Write("traffic: " + e.Message); ni = null; niId = null; }
                    Thread.Sleep(1000);
                }
            });
            t.IsBackground = true;
            t.Start();
        }
    }
}
