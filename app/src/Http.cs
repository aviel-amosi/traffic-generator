// A minimal HTTP/1.1 server on 127.0.0.1 (TcpListener: no administrator rights or URL reservation).
// One request per connection (Connection: close), except the event stream (SSE), which stays open.
using System;
using System.Collections.Generic;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Text;
using System.Threading;

namespace TrafficGenerator
{
    class HttpRequest
    {
        public string Method = "";
        public string Path = "";
        public string Query = "";
        public Dictionary<string, string> Headers = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
        public byte[] Body = new byte[0];

        public string BodyText { get { return Encoding.UTF8.GetString(Body); } }

        public Dictionary<string, object> BodyJson
        {
            get { return Json.ParseObject(BodyText) ?? new Dictionary<string, object>(); }
        }

        public string Param(string name)
        {
            foreach (string part in Query.Split('&'))
            {
                int eq = part.IndexOf('=');
                string k = eq < 0 ? part : part.Substring(0, eq);
                if (Uri.UnescapeDataString(k.Replace('+', ' ')) == name)
                    return eq < 0 ? "" : Uri.UnescapeDataString(part.Substring(eq + 1).Replace('+', ' '));
            }
            return null;
        }
    }

    class HttpResponse
    {
        readonly Stream stream;
        public bool Sent;

        public HttpResponse(Stream s) { stream = s; }

        static string Reason(int code)
        {
            switch (code)
            {
                case 200: return "OK";
                case 206: return "Partial Content";
                case 416: return "Range Not Satisfiable";
                case 400: return "Bad Request";
                case 403: return "Forbidden";
                case 404: return "Not Found";
                case 409: return "Conflict";
                default: return "Error";
            }
        }

        public void Send(int code, string contentType, byte[] body)
        {
            if (Sent) return;
            Sent = true;
            string head = "HTTP/1.1 " + code + " " + Reason(code) + "\r\n" +
                          "Content-Type: " + contentType + "\r\n" +
                          "Content-Length: " + body.Length + "\r\n" +
                          "Cache-Control: no-store\r\n" +
                          "X-Content-Type-Options: nosniff\r\n" +
                          "Connection: close\r\n\r\n";
            byte[] h = Encoding.ASCII.GetBytes(head);
            stream.Write(h, 0, h.Length);
            stream.Write(body, 0, body.Length);
            stream.Flush();
        }

        public void Json(object o) { Json(200, o); }

        public void Json(int code, object o)
        {
            Send(code, "application/json; charset=utf-8", Encoding.UTF8.GetBytes(TrafficGenerator.Json.Serialize(o)));
        }

        public void Text(int code, string text)
        {
            Send(code, "text/plain; charset=utf-8", Encoding.UTF8.GetBytes(text));
        }

        public void Error(int code, string message)
        {
            var d = new Dictionary<string, object>();
            d["ok"] = false;
            d["error"] = message;
            Json(code, d);
        }

        // A file, or the part of it a Range header asks for ("bytes=a-b", "bytes=a-", "bytes=-n"):
        // a <video> element needs ranges to jump in time. Sent in pieces, so a large file is fine.
        public void SendFile(string path, string contentType, string range)
        {
            if (Sent) return;
            using (var fs = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete))
            {
                long size = fs.Length, from = 0, to = size - 1;
                bool part = false;
                if (!string.IsNullOrEmpty(range) && range.StartsWith("bytes=") && range.IndexOf(',') < 0)
                {
                    string[] ab = range.Substring(6).Split('-');
                    long a = 0, b = 0;
                    bool hasA = false, hasB = false;
                    if (ab.Length == 2)
                    {
                        hasA = long.TryParse(ab[0], out a) && a >= 0;
                        hasB = long.TryParse(ab[1], out b) && b >= 0;
                    }
                    if (hasA) { from = a; if (hasB) to = Math.Min(b, size - 1); part = true; }
                    else if (hasB) { from = Math.Max(0, size - b); part = true; }
                    if (part && (from > to || from >= size))
                    {
                        Sent = true;
                        byte[] no = Encoding.ASCII.GetBytes("HTTP/1.1 416 " + Reason(416) + "\r\nContent-Range: bytes */" + size +
                                                           "\r\nContent-Length: 0\r\nConnection: close\r\n\r\n");
                        stream.Write(no, 0, no.Length);
                        stream.Flush();
                        return;
                    }
                }
                Sent = true;
                long count = to - from + 1;
                string head = "HTTP/1.1 " + (part ? 206 : 200) + " " + Reason(part ? 206 : 200) + "\r\n" +
                              "Content-Type: " + contentType + "\r\n" +
                              "Content-Length: " + count + "\r\n" +
                              (part ? "Content-Range: bytes " + from + "-" + to + "/" + size + "\r\n" : "") +
                              "Accept-Ranges: bytes\r\n" +
                              "Cache-Control: no-store\r\n" +
                              "X-Content-Type-Options: nosniff\r\n" +
                              "Connection: close\r\n\r\n";
                byte[] h = Encoding.ASCII.GetBytes(head);
                stream.Write(h, 0, h.Length);
                fs.Seek(from, SeekOrigin.Begin);
                var buf = new byte[64 * 1024];
                while (count > 0)
                {
                    int n = fs.Read(buf, 0, (int)Math.Min(buf.Length, count));
                    if (n <= 0) break;
                    stream.Write(buf, 0, n);
                    count -= n;
                }
                stream.Flush();
            }
        }

        // Starts a response that the caller keeps writing to (the video picture: one JPEG after another).
        public Stream BeginStream(string contentType)
        {
            Sent = true;
            byte[] h = Encoding.ASCII.GetBytes("HTTP/1.1 200 OK\r\nContent-Type: " + contentType + "\r\n" +
                                               "Cache-Control: no-store\r\nX-Content-Type-Options: nosniff\r\nConnection: close\r\n\r\n");
            stream.Write(h, 0, h.Length);
            stream.Flush();
            return stream;
        }

        // Starts an event stream; the caller keeps the returned stream open.
        public Stream BeginEventStream()
        {
            Sent = true;
            byte[] h = Encoding.ASCII.GetBytes("HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n" +
                                               "Cache-Control: no-store\r\nConnection: keep-alive\r\n\r\n");
            stream.Write(h, 0, h.Length);
            stream.Flush();
            return stream;
        }
    }

    class HttpServer
    {
        TcpListener listener;
        readonly Action<HttpRequest, HttpResponse> handler;
        public int Port;

        public HttpServer(Action<HttpRequest, HttpResponse> handler) { this.handler = handler; }

        public void Start(int port)
        {
            listener = new TcpListener(IPAddress.Loopback, port);
            listener.Start();
            Port = ((IPEndPoint)listener.LocalEndpoint).Port;
            var t = new Thread(AcceptLoop);
            t.IsBackground = true;
            t.Start();
        }

        void AcceptLoop()
        {
            while (true)
            {
                TcpClient c;
                try { c = listener.AcceptTcpClient(); }
                catch { return; }
                ThreadPool.QueueUserWorkItem(delegate { Serve(c); });
            }
        }

        void Serve(TcpClient client)
        {
            try
            {
                client.NoDelay = true;
                NetworkStream ns = client.GetStream();
                ns.ReadTimeout = 15000;
                HttpRequest req = Read(ns);
                if (req == null) return;
                var res = new HttpResponse(ns);
                // Only this app's own page may talk to it: the Host must be ours (no DNS rebinding), and
                // every POST must carry X-TG, which a page of another site cannot send without CORS.
                string host;
                req.Headers.TryGetValue("Host", out host);
                if (host != "127.0.0.1:" + Port && host != "localhost:" + Port) { res.Error(403, "Forbidden host"); return; }
                if (req.Method == "POST" && !req.Headers.ContainsKey("X-TG")) { res.Error(403, "Missing X-TG header"); return; }
                ns.ReadTimeout = Timeout.Infinite;
                try { handler(req, res); }
                catch (Exception e)
                {
                    Log.Write("request " + req.Path + ": " + e);
                    if (!res.Sent) res.Error(500, e.Message);
                }
            }
            catch (Exception e) { Log.Write("connection: " + e.Message); }
            finally { try { client.Close(); } catch { } }
        }

        static HttpRequest Read(NetworkStream ns)
        {
            var buf = new List<byte>();
            var one = new byte[4096];
            int headerEnd = -1;
            while (headerEnd < 0)
            {
                int n = ns.Read(one, 0, one.Length);
                if (n <= 0) return null;
                for (int i = 0; i < n; i++) buf.Add(one[i]);
                headerEnd = Find(buf);
                if (buf.Count > 65536 && headerEnd < 0) return null;
            }
            string head = Encoding.ASCII.GetString(buf.ToArray(), 0, headerEnd);
            string[] lines = head.Split(new[] { "\r\n" }, StringSplitOptions.None);
            string[] first = lines[0].Split(' ');
            if (first.Length < 2) return null;
            var req = new HttpRequest();
            req.Method = first[0].ToUpperInvariant();
            string target = first[1];
            int q = target.IndexOf('?');
            req.Path = q < 0 ? target : target.Substring(0, q);
            req.Query = q < 0 ? "" : target.Substring(q + 1);
            for (int i = 1; i < lines.Length; i++)
            {
                int c = lines[i].IndexOf(':');
                if (c > 0) req.Headers[lines[i].Substring(0, c).Trim()] = lines[i].Substring(c + 1).Trim();
            }
            int len = 0;
            string cl;
            if (req.Headers.TryGetValue("Content-Length", out cl)) int.TryParse(cl, out len);
            if (len < 0 || len > 10 * 1024 * 1024) return null;
            var body = new byte[len];
            int have = buf.Count - (headerEnd + 4);
            if (have > len) have = len;
            buf.CopyTo(headerEnd + 4, body, 0, have);
            while (have < len)
            {
                int n = ns.Read(body, have, len - have);
                if (n <= 0) return null;
                have += n;
            }
            req.Body = body;
            return req;
        }

        static int Find(List<byte> b)
        {
            for (int i = 3; i < b.Count; i++)
                if (b[i - 3] == 13 && b[i - 2] == 10 && b[i - 1] == 13 && b[i] == 10) return i - 3;
            return -1;
        }
    }

    // Server-sent events: every open window gets every event.
    static class Hub
    {
        class Client
        {
            public Stream S;
            public ManualResetEvent Done = new ManualResetEvent(false);
        }

        static readonly List<Client> clients = new List<Client>();
        public static DateTime LastClientSeen = DateTime.MinValue;
        public static bool EverConnected;

        public static int Count { get { lock (clients) return clients.Count; } }

        // Blocks until the client goes away.
        public static void Serve(Stream s, object hello)
        {
            var c = new Client { S = s };
            lock (clients) { clients.Add(c); EverConnected = true; LastClientSeen = DateTime.UtcNow; }
            if (hello != null) SendTo(c, Encode(hello));
            c.Done.WaitOne();
        }

        static byte[] Encode(object ev) { return Encoding.UTF8.GetBytes("data: " + Json.Serialize(ev) + "\n\n"); }

        static void SendTo(Client c, byte[] data)
        {
            try { lock (c) { c.S.Write(data, 0, data.Length); c.S.Flush(); } }
            catch
            {
                lock (clients) { clients.Remove(c); LastClientSeen = DateTime.UtcNow; }
                c.Done.Set();
            }
        }

        public static void Broadcast(object ev) { SendAll(Encode(ev)); }

        static void SendAll(byte[] data)
        {
            Client[] copy;
            lock (clients) { copy = clients.ToArray(); if (copy.Length > 0) LastClientSeen = DateTime.UtcNow; }
            foreach (var c in copy) SendTo(c, data);
        }

        public static void StartKeepAlive()
        {
            var t = new Thread(delegate ()
            {
                byte[] ping = Encoding.ASCII.GetBytes(": ping\n\n");
                while (true) { Thread.Sleep(5000); SendAll(ping); }
            });
            t.IsBackground = true;
            t.Start();
        }
    }
}
