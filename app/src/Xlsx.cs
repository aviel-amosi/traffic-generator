// A small .xlsx writer: sheets of rows, a bold frozen header with filters, numbers stored as numbers,
// column widths from the content, right-to-left sheets for Hebrew. The file is a zip of SpreadsheetML
// parts, written here with DeflateStream (System.dll), so nothing else has to be referenced or installed.
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Text;

namespace TrafficGenerator
{
    class XlsxSheet
    {
        public string Name;
        public string[] Header;
        public readonly List<object[]> Rows = new List<object[]>();
        public XlsxSheet(string name, params string[] header) { Name = name; Header = header; }
        public void Add(params object[] row) { Rows.Add(row); }
    }

    static class Xlsx
    {
        public static void Write(string path, IList<XlsxSheet> sheets, bool rtl)
        {
            var zip = new ZipWriter();
            var sb = new StringBuilder();
            sb.Append("<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>");
            sb.Append("<Types xmlns=\"http://schemas.openxmlformats.org/package/2006/content-types\">");
            sb.Append("<Default Extension=\"rels\" ContentType=\"application/vnd.openxmlformats-package.relationships+xml\"/>");
            sb.Append("<Default Extension=\"xml\" ContentType=\"application/xml\"/>");
            sb.Append("<Override PartName=\"/xl/workbook.xml\" ContentType=\"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml\"/>");
            sb.Append("<Override PartName=\"/xl/styles.xml\" ContentType=\"application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml\"/>");
            for (int i = 0; i < sheets.Count; i++)
                sb.Append("<Override PartName=\"/xl/worksheets/sheet" + (i + 1) + ".xml\" ContentType=\"application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml\"/>");
            sb.Append("</Types>");
            zip.Add("[Content_Types].xml", sb.ToString());

            zip.Add("_rels/.rels", "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>" +
                "<Relationships xmlns=\"http://schemas.openxmlformats.org/package/2006/relationships\">" +
                "<Relationship Id=\"rId1\" Type=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument\" Target=\"xl/workbook.xml\"/>" +
                "</Relationships>");

            sb.Clear();
            sb.Append("<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>");
            sb.Append("<workbook xmlns=\"http://schemas.openxmlformats.org/spreadsheetml/2006/main\" xmlns:r=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships\">");
            sb.Append("<bookViews><workbookView/></bookViews><sheets>");
            var used = new HashSet<string>();
            for (int i = 0; i < sheets.Count; i++)
            {
                string n = SheetName(sheets[i].Name, used);
                sb.Append("<sheet name=\"" + Esc(n) + "\" sheetId=\"" + (i + 1) + "\" r:id=\"rId" + (i + 1) + "\"/>");
            }
            sb.Append("</sheets><definedNames>");
            for (int i = 0; i < sheets.Count; i++)
            {
                if (sheets[i].Rows.Count == 0) continue;
                sb.Append("<definedName name=\"_xlnm._FilterDatabase\" localSheetId=\"" + i + "\" hidden=\"1\">'" +
                          Esc(SheetNameAt(sheets, i).Replace("'", "''")) + "'!" + FilterRef(sheets[i], true) + "</definedName>");
            }
            sb.Append("</definedNames></workbook>");
            zip.Add("xl/workbook.xml", sb.ToString().Replace("<definedNames></definedNames>", ""));

            sb.Clear();
            sb.Append("<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>");
            sb.Append("<Relationships xmlns=\"http://schemas.openxmlformats.org/package/2006/relationships\">");
            for (int i = 0; i < sheets.Count; i++)
                sb.Append("<Relationship Id=\"rId" + (i + 1) + "\" Type=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet\" Target=\"worksheets/sheet" + (i + 1) + ".xml\"/>");
            sb.Append("<Relationship Id=\"rId" + (sheets.Count + 1) + "\" Type=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles\" Target=\"styles.xml\"/>");
            sb.Append("</Relationships>");
            zip.Add("xl/_rels/workbook.xml.rels", sb.ToString());

            // 0 normal, 1 header (bold, white on graphite), 2 number with up to 3 decimals
            zip.Add("xl/styles.xml", "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>" +
                "<styleSheet xmlns=\"http://schemas.openxmlformats.org/spreadsheetml/2006/main\">" +
                "<numFmts count=\"1\"><numFmt numFmtId=\"164\" formatCode=\"0.###\"/></numFmts>" +
                "<fonts count=\"2\"><font><sz val=\"11\"/><name val=\"Calibri\"/></font>" +
                "<font><b/><sz val=\"11\"/><color rgb=\"FFF3E3C3\"/><name val=\"Calibri\"/></font></fonts>" +
                "<fills count=\"3\"><fill><patternFill patternType=\"none\"/></fill><fill><patternFill patternType=\"gray125\"/></fill>" +
                "<fill><patternFill patternType=\"solid\"><fgColor rgb=\"FF2B2A28\"/><bgColor indexed=\"64\"/></patternFill></fill></fills>" +
                "<borders count=\"2\"><border><left/><right/><top/><bottom/><diagonal/></border>" +
                "<border><left/><right/><top/><bottom style=\"medium\"><color rgb=\"FFC9A45C\"/></bottom><diagonal/></border></borders>" +
                "<cellStyleXfs count=\"1\"><xf numFmtId=\"0\" fontId=\"0\" fillId=\"0\" borderId=\"0\"/></cellStyleXfs>" +
                "<cellXfs count=\"3\"><xf numFmtId=\"0\" fontId=\"0\" fillId=\"0\" borderId=\"0\" xfId=\"0\"/>" +
                "<xf numFmtId=\"0\" fontId=\"1\" fillId=\"2\" borderId=\"1\" xfId=\"0\" applyFont=\"1\" applyFill=\"1\" applyBorder=\"1\"/>" +
                "<xf numFmtId=\"164\" fontId=\"0\" fillId=\"0\" borderId=\"0\" xfId=\"0\" applyNumberFormat=\"1\"/></cellXfs>" +
                "<cellStyles count=\"1\"><cellStyle name=\"Normal\" xfId=\"0\" builtinId=\"0\"/></cellStyles>" +
                "</styleSheet>");

            for (int i = 0; i < sheets.Count; i++) zip.Add("xl/worksheets/sheet" + (i + 1) + ".xml", Sheet(sheets[i], rtl));
            zip.Save(path);
        }

        static string SheetNameAt(IList<XlsxSheet> sheets, int index)
        {
            var used = new HashSet<string>();
            string n = null;
            for (int i = 0; i <= index; i++) n = SheetName(sheets[i].Name, used);
            return n;
        }

        static string SheetName(string name, HashSet<string> used)
        {
            var sb = new StringBuilder();
            foreach (char c in name ?? "Sheet") if ("[]:*?/\\".IndexOf(c) < 0) sb.Append(c);
            string n = sb.ToString().Trim();
            if (n.Length == 0) n = "Sheet";
            if (n.Length > 31) n = n.Substring(0, 31);
            string b = n;
            for (int k = 2; used.Contains(n.ToLowerInvariant()); k++) n = (b.Length > 28 ? b.Substring(0, 28) : b) + " " + k;
            used.Add(n.ToLowerInvariant());
            return n;
        }

        static string FilterRef(XlsxSheet s, bool absolute)
        {
            string a = absolute ? "$" : "";
            return a + "A" + a + "1:" + a + Col(s.Header.Length - 1) + a + (s.Rows.Count + 1);
        }

        static string Sheet(XlsxSheet s, bool rtl)
        {
            int cols = s.Header.Length;
            var width = new double[cols];
            for (int c = 0; c < cols; c++) width[c] = Math.Max(8, Len(s.Header[c]) + 3);
            foreach (var r in s.Rows.Take(500))
                for (int c = 0; c < cols && c < r.Length; c++) width[c] = Math.Max(width[c], Math.Min(70, Len(Text(r[c])) + 2));

            var sb = new StringBuilder();
            sb.Append("<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>");
            sb.Append("<worksheet xmlns=\"http://schemas.openxmlformats.org/spreadsheetml/2006/main\" xmlns:r=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships\">");
            sb.Append("<sheetViews><sheetView workbookViewId=\"0\"" + (rtl ? " rightToLeft=\"1\"" : "") + ">");
            sb.Append("<pane ySplit=\"1\" topLeftCell=\"A2\" activePane=\"bottomLeft\" state=\"frozen\"/><selection pane=\"bottomLeft\" activeCell=\"A2\" sqref=\"A2\"/>");
            sb.Append("</sheetView></sheetViews><sheetFormatPr defaultRowHeight=\"15\"/><cols>");
            for (int c = 0; c < cols; c++)
                sb.Append("<col min=\"" + (c + 1) + "\" max=\"" + (c + 1) + "\" width=\"" + width[c].ToString("0.#", CultureInfo.InvariantCulture) + "\" customWidth=\"1\"/>");
            sb.Append("</cols><sheetData>");
            Row(sb, 1, s.Header.Cast<object>().ToArray(), true);
            for (int i = 0; i < s.Rows.Count; i++) Row(sb, i + 2, s.Rows[i], false);
            sb.Append("</sheetData>");
            if (s.Rows.Count > 0) sb.Append("<autoFilter ref=\"" + FilterRef(s, false) + "\"/>");
            sb.Append("<pageMargins left=\"0.7\" right=\"0.7\" top=\"0.75\" bottom=\"0.75\" header=\"0.3\" footer=\"0.3\"/>");
            sb.Append("</worksheet>");
            return sb.ToString();
        }

        static void Row(StringBuilder sb, int r, object[] cells, bool header)
        {
            sb.Append("<row r=\"" + r + "\">");
            for (int c = 0; c < cells.Length; c++)
            {
                object v = cells[c];
                if (v == null) continue;
                string refc = Col(c) + r;
                if (!header && IsNumber(v))
                {
                    double d = Convert.ToDouble(v, CultureInfo.InvariantCulture);
                    if (double.IsNaN(d) || double.IsInfinity(d)) continue;
                    sb.Append("<c r=\"" + refc + "\" s=\"2\"><v>" + d.ToString("R", CultureInfo.InvariantCulture) + "</v></c>");
                }
                else if (v is bool)
                {
                    sb.Append("<c r=\"" + refc + "\" t=\"b\"><v>" + ((bool)v ? "1" : "0") + "</v></c>");
                }
                else
                {
                    string t = Text(v);
                    if (t.Length > 32000) t = t.Substring(0, 32000);
                    sb.Append("<c r=\"" + refc + "\" t=\"inlineStr\"" + (header ? " s=\"1\"" : "") + "><is><t xml:space=\"preserve\">" + Esc(t) + "</t></is></c>");
                }
            }
            sb.Append("</row>");
        }

        static bool IsNumber(object v)
        {
            return v is int || v is long || v is double || v is float || v is decimal || v is short;
        }

        static string Text(object v)
        {
            if (v == null) return "";
            if (IsNumber(v)) return Convert.ToDouble(v, CultureInfo.InvariantCulture).ToString("0.###", CultureInfo.InvariantCulture);
            return Convert.ToString(v, CultureInfo.InvariantCulture);
        }

        static int Len(string s)
        {
            if (string.IsNullOrEmpty(s)) return 0;
            int n = 0;
            foreach (string line in s.Split('\n')) n = Math.Max(n, line.Length);
            return n;
        }

        public static string Col(int i)
        {
            string s = "";
            i++;
            while (i > 0) { int m = (i - 1) % 26; s = (char)('A' + m) + s; i = (i - 1) / 26; }
            return s;
        }

        static string Esc(string s)
        {
            var sb = new StringBuilder(s.Length + 16);
            foreach (char c in s)
            {
                switch (c)
                {
                    case '&': sb.Append("&amp;"); break;
                    case '<': sb.Append("&lt;"); break;
                    case '>': sb.Append("&gt;"); break;
                    case '"': sb.Append("&quot;"); break;
                    default:
                        if (c < 0x20 && c != '\t' && c != '\n' && c != '\r') break;   // not allowed in XML
                        if (c == 0xFFFE || c == 0xFFFF) break;
                        sb.Append(c);
                        break;
                }
            }
            return sb.ToString();
        }
    }

    // A zip file (deflate, UTF-8 names): enough for .xlsx.
    class ZipWriter
    {
        class Entry { public string Name; public byte[] Data; public byte[] Packed; public uint Crc; public long Offset; }
        readonly List<Entry> entries = new List<Entry>();

        public void Add(string name, string text) { Add(name, new UTF8Encoding(false).GetBytes(text)); }

        public void Add(string name, byte[] data)
        {
            var ms = new MemoryStream();
            using (var ds = new DeflateStream(ms, CompressionMode.Compress, true)) ds.Write(data, 0, data.Length);
            entries.Add(new Entry { Name = name, Data = data, Packed = ms.ToArray(), Crc = Crc32(data) });
        }

        public void Save(string path)
        {
            DateTime now = DateTime.Now;
            ushort dosTime = (ushort)((now.Hour << 11) | (now.Minute << 5) | (now.Second / 2));
            ushort dosDate = (ushort)(((now.Year - 1980) << 9) | (now.Month << 5) | now.Day);
            string tmp = path + ".part";
            using (var fs = new FileStream(tmp, FileMode.Create, FileAccess.Write))
            using (var w = new BinaryWriter(fs))
            {
                foreach (var e in entries)
                {
                    byte[] name = Encoding.UTF8.GetBytes(e.Name);
                    e.Offset = fs.Position;
                    w.Write(0x04034b50u); w.Write((ushort)20); w.Write((ushort)0x0800); w.Write((ushort)8);
                    w.Write(dosTime); w.Write(dosDate); w.Write(e.Crc);
                    w.Write((uint)e.Packed.Length); w.Write((uint)e.Data.Length);
                    w.Write((ushort)name.Length); w.Write((ushort)0); w.Write(name);
                    w.Write(e.Packed);
                }
                long cd = fs.Position;
                foreach (var e in entries)
                {
                    byte[] name = Encoding.UTF8.GetBytes(e.Name);
                    w.Write(0x02014b50u); w.Write((ushort)20); w.Write((ushort)20); w.Write((ushort)0x0800); w.Write((ushort)8);
                    w.Write(dosTime); w.Write(dosDate); w.Write(e.Crc);
                    w.Write((uint)e.Packed.Length); w.Write((uint)e.Data.Length);
                    w.Write((ushort)name.Length); w.Write((ushort)0); w.Write((ushort)0);
                    w.Write((ushort)0); w.Write((ushort)0); w.Write(0u); w.Write((uint)e.Offset);
                    w.Write(name);
                }
                long cdEnd = fs.Position;
                w.Write(0x06054b50u); w.Write((ushort)0); w.Write((ushort)0);
                w.Write((ushort)entries.Count); w.Write((ushort)entries.Count);
                w.Write((uint)(cdEnd - cd)); w.Write((uint)cd); w.Write((ushort)0);
            }
            if (File.Exists(path)) File.Delete(path);
            File.Move(tmp, path);
        }

        static uint[] table;
        static uint Crc32(byte[] data)
        {
            if (table == null)
            {
                var t = new uint[256];
                for (uint i = 0; i < 256; i++)
                {
                    uint c = i;
                    for (int k = 0; k < 8; k++) c = (c & 1) != 0 ? 0xEDB88320u ^ (c >> 1) : c >> 1;
                    t[i] = c;
                }
                table = t;
            }
            uint crc = 0xFFFFFFFFu;
            foreach (byte b in data) crc = table[(crc ^ b) & 0xFF] ^ (crc >> 8);
            return crc ^ 0xFFFFFFFFu;
        }
    }
}
