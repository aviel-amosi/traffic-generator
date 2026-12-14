// JSON helpers on top of the Framework's JavaScriptSerializer (System.Web.Extensions), plus a
// pretty printer that writes network_profiles.json in the same 2-space layout as setup_network.ps1.
using System;
using System.Collections;
using System.Collections.Generic;
using System.Globalization;
using System.Text;
using System.Web.Script.Serialization;

namespace TrafficGenerator
{
    static class Json
    {
        static JavaScriptSerializer Make()
        {
            var s = new JavaScriptSerializer();
            s.MaxJsonLength = int.MaxValue;
            s.RecursionLimit = 200;
            return s;
        }

        public static string Serialize(object o) { return Make().Serialize(o); }

        public static object Parse(string text) { return Make().DeserializeObject(text); }

        // null when the text is not a JSON object
        public static Dictionary<string, object> ParseObject(string text)
        {
            try { return Parse(text) as Dictionary<string, object>; }
            catch { return null; }
        }

        public static Dictionary<string, object> Obj(object o) { return o as Dictionary<string, object>; }

        public static object Get(Dictionary<string, object> d, string key)
        {
            object v;
            if (d != null && d.TryGetValue(key, out v)) return v;
            return null;
        }

        public static string Str(Dictionary<string, object> d, string key)
        {
            object v = Get(d, key);
            return v == null ? null : Convert.ToString(v, CultureInfo.InvariantCulture);
        }

        public static bool Bool(Dictionary<string, object> d, string key)
        {
            object v = Get(d, key);
            if (v is bool) return (bool)v;
            return false;
        }

        public static int Int(Dictionary<string, object> d, string key, int def)
        {
            object v = Get(d, key);
            if (v == null) return def;
            try { return Convert.ToInt32(v, CultureInfo.InvariantCulture); } catch { return def; }
        }

        public static object[] Arr(Dictionary<string, object> d, string key)
        {
            object v = Get(d, key);
            if (v is object[]) return (object[])v;
            var list = v as ArrayList;
            if (list != null) return list.ToArray();
            return new object[0];
        }

        // ------------------------------------------------------------ pretty printer
        public static string Pretty(object o)
        {
            var sb = new StringBuilder();
            Write(sb, o, "");
            return sb.ToString();
        }

        static void Write(StringBuilder sb, object o, string ind)
        {
            string in2 = ind + "  ";
            if (o == null) { sb.Append("null"); return; }
            if (o is bool) { sb.Append((bool)o ? "true" : "false"); return; }
            if (o is string) { sb.Append(Quote((string)o)); return; }
            if (o is int || o is long || o is short || o is byte || o is uint || o is ulong)
            {
                sb.Append(Convert.ToString(o, CultureInfo.InvariantCulture)); return;
            }
            if (o is decimal || o is double || o is float)
            {
                sb.Append(Convert.ToString(o, CultureInfo.InvariantCulture)); return;
            }
            var dict = o as IDictionary;
            if (dict != null)
            {
                if (dict.Count == 0) { sb.Append("{}"); return; }
                sb.Append("{\n");
                bool first = true;
                foreach (DictionaryEntry e in dict)
                {
                    if (!first) sb.Append(",\n");
                    first = false;
                    sb.Append(in2).Append(Quote(Convert.ToString(e.Key))).Append(": ");
                    Write(sb, e.Value, in2);
                }
                sb.Append("\n").Append(ind).Append("}");
                return;
            }
            var en = o as IEnumerable;
            if (en != null)
            {
                var items = new List<object>();
                foreach (object x in en) items.Add(x);
                if (items.Count == 0) { sb.Append("[]"); return; }
                sb.Append("[\n");
                for (int i = 0; i < items.Count; i++)
                {
                    if (i > 0) sb.Append(",\n");
                    sb.Append(in2);
                    Write(sb, items[i], in2);
                }
                sb.Append("\n").Append(ind).Append("]");
                return;
            }
            sb.Append(Quote(Convert.ToString(o, CultureInfo.InvariantCulture)));
        }

        public static string Quote(string s)
        {
            var sb = new StringBuilder("\"");
            foreach (char c in s)
            {
                switch (c)
                {
                    case '"': sb.Append("\\\""); break;
                    case '\\': sb.Append("\\\\"); break;
                    case '\n': sb.Append("\\n"); break;
                    case '\r': sb.Append("\\r"); break;
                    case '\t': sb.Append("\\t"); break;
                    default:
                        if (c < 0x20) sb.Append("\\u").Append(((int)c).ToString("x4"));
                        else sb.Append(c);
                        break;
                }
            }
            return sb.Append("\"").ToString();
        }
    }
}
