// network_profiles.json: read it, and edit one profile with the same rules as Edit-Profile in
// setup_network.ps1 (the PC's gateway = GDT, the Jetson's route to the PC's subnet via the ADT).
using System;
using System.Collections.Generic;
using System.IO;
using System.Net;
using System.Text;

namespace TrafficGenerator
{
    static class Profiles
    {
        public static string FilePath { get { return Path.Combine(App.WindowsDir, "network_profiles.json"); } }
        public static string LastRunPath { get { return Path.Combine(App.WindowsDir, "last_run.json"); } }

        public static Dictionary<string, object> Load()
        {
            try { return Json.ParseObject(File.ReadAllText(FilePath, Encoding.UTF8)); }
            catch { return null; }
        }

        public static Dictionary<string, object> LastRun()
        {
            try { return File.Exists(LastRunPath) ? Json.ParseObject(File.ReadAllText(LastRunPath, Encoding.UTF8)) : null; }
            catch { return null; }
        }

        // ------------------------------------------------------------ address arithmetic
        public static bool IsIPv4(string s)
        {
            if (string.IsNullOrEmpty(s)) return false;
            string[] p = s.Split('.');
            if (p.Length != 4) return false;
            foreach (string x in p)
            {
                int n;
                if (x.Length == 0 || x.Length > 3 || !int.TryParse(x, out n) || n < 0 || n > 255) return false;
            }
            return true;
        }

        static uint ToUInt(string ip)
        {
            byte[] b = IPAddress.Parse(ip).GetAddressBytes();
            return ((uint)b[0] << 24) | ((uint)b[1] << 16) | ((uint)b[2] << 8) | b[3];
        }

        static string FromUInt(uint v)
        {
            return ((v >> 24) & 255) + "." + ((v >> 16) & 255) + "." + ((v >> 8) & 255) + "." + (v & 255);
        }

        static uint Mask(int p) { return p == 0 ? 0u : uint.MaxValue << (32 - p); }

        // "24", "/24" or "255.255.255.0" -> 24; -1 when invalid (1..30 like the script)
        public static int ToPrefix(string s)
        {
            if (s == null) return -1;
            s = s.Trim().TrimStart('/');
            int n;
            if (int.TryParse(s, out n)) return (n >= 1 && n <= 30) ? n : -1;
            if (!IsIPv4(s)) return -1;
            uint m = ToUInt(s);
            int bits = 0;
            while (bits < 32 && (m & (1u << (31 - bits))) != 0) bits++;
            if (Mask(bits) != m || bits < 1 || bits > 30) return -1;
            return bits;
        }

        public static bool Overlap(string ipA, int pA, string ipB, int pB)
        {
            int p = Math.Min(pA, pB);
            return (ToUInt(ipA) & Mask(p)) == (ToUInt(ipB) & Mask(p));
        }

        public static string Network(string ip, int p) { return FromUInt(ToUInt(ip) & Mask(p)) + "/" + p; }

        public static string FirstVia(Dictionary<string, object> side)
        {
            object[] r = Json.Arr(side, "routes");
            if (r.Length == 0) return "";
            return Json.Str(Json.Obj(r[0]), "via") ?? "";
        }

        // ------------------------------------------------------------ edit
        // values: pcIp, pcMask, pcGw, jetsonIp, jetsonMask, jetsonGw, radio. Returns the errors (field -> message);
        // empty means saved.
        public static Dictionary<string, object> Save(string name, Dictionary<string, object> values, out Dictionary<string, object> saved)
        {
            saved = null;
            var err = new Dictionary<string, object>();
            var cfg = Load();
            if (cfg == null) { err["_"] = "network_profiles.json could not be read."; return err; }
            var profiles = Json.Obj(Json.Get(cfg, "profiles"));
            var prof = Json.Obj(Json.Get(profiles, name));
            if (prof == null) { err["_"] = "No profile named '" + name + "'."; return err; }
            var mgmt = Json.Obj(Json.Get(cfg, "management"));
            string mgmtPc = Json.Str(mgmt, "pc") ?? "10.99.0.1";
            int mgmtPrefix = Json.Int(mgmt, "prefix", 24);
            var pc = Json.Obj(Json.Get(prof, "pc"));
            var js = Json.Obj(Json.Get(prof, "jetson"));
            bool routed = Json.Arr(pc, "routes").Length > 0;

            string pcIp = (Json.Str(values, "pcIp") ?? "").Trim();
            string jsIp = (Json.Str(values, "jetsonIp") ?? "").Trim();
            int pcP = ToPrefix(Json.Str(values, "pcMask"));
            int jsP = ToPrefix(Json.Str(values, "jetsonMask"));
            string pcGw = (Json.Str(values, "pcGw") ?? "").Trim();
            string jsGw = (Json.Str(values, "jetsonGw") ?? "").Trim();
            string radio = (Json.Str(values, "radio") ?? "").Trim();
            if (radio == "-") radio = "";

            const string ipErr = "Not a valid IPv4 address.";
            const string maskErr = "Not a valid mask (for example 24 or 255.255.255.0).";
            if (!IsIPv4(pcIp)) err["pcIp"] = ipErr;
            if (pcP < 0) err["pcMask"] = maskErr;
            if (!IsIPv4(jsIp)) err["jetsonIp"] = ipErr;
            if (jsP < 0) err["jetsonMask"] = maskErr;
            if (err.Count > 0) return err;

            if (routed)
            {
                if (!IsIPv4(pcGw) || pcGw == pcIp || !Overlap(pcGw, 32, pcIp, pcP))
                    err["pcGw"] = "Must be an IPv4 address in the PC's subnet (" + Network(pcIp, pcP) + "), other than the PC's IP.";
                if (!IsIPv4(jsGw) || jsGw == jsIp || !Overlap(jsGw, 32, jsIp, jsP))
                    err["jetsonGw"] = "Must be an IPv4 address in the Jetson's subnet (" + Network(jsIp, jsP) + "), other than the Jetson's IP.";
                if (radio != "" && (!IsIPv4(radio) || radio == pcIp || radio == jsIp))
                    err["radio"] = "Must be an IPv4 address other than the PC's and the Jetson's IP, or empty for none.";
                if (err.Count > 0) return err;
            }

            bool sameNet = Overlap(pcIp, pcP, jsIp, jsP);
            string problem = null;
            if (pcIp == jsIp) problem = "The PC and the Jetson cannot have the same IP.";
            else if (routed && sameNet) problem = "Through the modems the PC and the Jetson must be in different subnets.";
            else if (!routed && (!sameNet || pcP != jsP)) problem = "On the direct cable both sides must be in the same subnet, with the same mask.";
            else if (Overlap(pcIp, pcP, mgmtPc, mgmtPrefix) || Overlap(jsIp, jsP, mgmtPc, mgmtPrefix))
                problem = "This overlaps the management subnet " + Network(mgmtPc, mgmtPrefix) + ".";
            if (problem != null) { err["_"] = problem; return err; }

            pc["ip"] = pcIp;
            pc["prefix"] = pcP;
            js["ip"] = jsIp;
            js["prefix"] = jsP;
            if (routed)
            {
                var pcRoutes = new List<object>();
                pcRoutes.Add(Route("0.0.0.0/0", pcGw));
                // The Jetson as this PC reaches it: a route of its own, so that Wi-Fi's default gateway cannot take it.
                if (radio != "") pcRoutes.Add(Route(radio + "/32", pcGw));
                pc["routes"] = pcRoutes;
                var jsRoutes = new List<object>();
                jsRoutes.Add(Route(Network(pcIp, pcP), jsGw));
                js["routes"] = jsRoutes;
                if (radio != "") prof["adt_radio_ip"] = radio;
                else prof.Remove("adt_radio_ip");
            }
            prof["confirmed"] = true;
            prof.Remove("note");

            if (Jobs.IsRunning && Jobs.Current.Kind == "setup") { err["_"] = "Wait until the network setup that is running ends."; return err; }
            // Same layout as setup_network.ps1 writes; keep the line endings the file already has (a git checkout may use CRLF).
            string text = Json.Pretty(cfg) + "\n";
            if (File.Exists(FilePath) && File.ReadAllText(FilePath).Contains("\r\n")) text = text.Replace("\n", "\r\n");
            File.WriteAllText(FilePath, text, new UTF8Encoding(false));
            Log.Write("profile " + name + " saved");
            saved = prof;
            return err;
        }

        static Dictionary<string, object> Route(string to, string via)
        {
            var d = new Dictionary<string, object>();
            d["to"] = to;
            d["via"] = via;
            return d;
        }
    }
}
