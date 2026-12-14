# Builds app\obj\TrafficGenerator.exe with the C# compiler that comes with Windows (.NET Framework 4.x):
# nothing has to be installed. The interface (app\web) is built into the EXE.
# Optional: TrafficGenerator.bat runs the same app without an EXE. The EXE is for PCs where IT has
# signed or allowed it (Defender's rule for new executables blocks an unsigned one on the company PCs).
# It also writes app\web\icon.png.
#
#   app\build.bat
param([string]$Out = "")

$ErrorActionPreference = "Stop"
$here = $PSScriptRoot
$repo = Split-Path $here -Parent
if (-not $Out) { $Out = Join-Path $here "obj\TrafficGenerator.exe" }

$csc = Join-Path $env:WINDIR "Microsoft.NET\Framework64\v4.0.30319\csc.exe"
if (-not (Test-Path $csc)) { $csc = Join-Path $env:WINDIR "Microsoft.NET\Framework\v4.0.30319\csc.exe" }
if (-not (Test-Path $csc)) { Write-Host "The .NET Framework 4 C# compiler (csc.exe) was not found." -ForegroundColor Red; exit 1 }

# ---- the icon: a gold diamond-shaped network mark on graphite, drawn here (PNG frames inside an .ico)
Add-Type -AssemblyName System.Drawing
function New-IconPng([int]$size) {
    $bmp = New-Object Drawing.Bitmap $size, $size
    $g = [Drawing.Graphics]::FromImage($bmp)
    $g.SmoothingMode = "AntiAlias"
    $g.Clear([Drawing.Color]::Transparent)
    $r = [single]($size * 0.22)
    $path = New-Object Drawing.Drawing2D.GraphicsPath
    $w = [single]($size - 1)
    $path.AddArc(0, 0, $r, $r, 180, 90); $path.AddArc($w - $r, 0, $r, $r, 270, 90)
    $path.AddArc($w - $r, $w - $r, $r, $r, 0, 90); $path.AddArc(0, $w - $r, $r, $r, 90, 90); $path.CloseFigure()
    $bg = New-Object Drawing.Drawing2D.LinearGradientBrush((New-Object Drawing.PointF 0, 0), (New-Object Drawing.PointF $size, $size),
        [Drawing.Color]::FromArgb(255, 34, 35, 40), [Drawing.Color]::FromArgb(255, 14, 15, 18))
    $g.FillPath($bg, $path)
    $gold = [Drawing.Color]::FromArgb(255, 201, 164, 92)
    $pen = New-Object Drawing.Pen $gold, ([single][Math]::Max(1.2, $size / 22))
    $g.DrawPath((New-Object Drawing.Pen ([Drawing.Color]::FromArgb(90, 201, 164, 92)), 1), $path)
    $c = $size / 2.0; $d = $size * 0.30
    $pts = @((New-Object Drawing.PointF $c, ($c - $d)), (New-Object Drawing.PointF ($c + $d), $c),
             (New-Object Drawing.PointF $c, ($c + $d)), (New-Object Drawing.PointF ($c - $d), $c))
    $g.DrawPolygon($pen, [Drawing.PointF[]]$pts)
    $g.DrawLine($pen, $pts[3], $pts[1])
    $dot = [single]([Math]::Max(2, $size / 9))
    $brush = New-Object Drawing.SolidBrush $gold
    foreach ($p in @($pts[3], $pts[1])) { $g.FillEllipse($brush, $p.X - $dot / 2, $p.Y - $dot / 2, $dot, $dot) }
    $g.Dispose()
    $ms = New-Object IO.MemoryStream
    $bmp.Save($ms, [Drawing.Imaging.ImageFormat]::Png)
    $bmp.Dispose()
    return , $ms.ToArray()
}
$obj = Join-Path $here "obj"
New-Item -ItemType Directory -Force -Path $obj | Out-Null
$ico = Join-Path $obj "app.ico"
$sizes = @(16, 24, 32, 48, 64, 256)
$pngs = @($sizes | ForEach-Object { , (New-IconPng $_) })
$fs = [IO.File]::Create($ico)
$bw = New-Object IO.BinaryWriter $fs
$bw.Write([uint16]0); $bw.Write([uint16]1); $bw.Write([uint16]$sizes.Count)
$offset = 6 + 16 * $sizes.Count
for ($i = 0; $i -lt $sizes.Count; $i++) {
    $s = $sizes[$i]; $b = if ($s -ge 256) { 0 } else { $s }
    $bw.Write([byte]$b); $bw.Write([byte]$b); $bw.Write([byte]0); $bw.Write([byte]0)
    $bw.Write([uint16]1); $bw.Write([uint16]32); $bw.Write([uint32]$pngs[$i].Length); $bw.Write([uint32]$offset)
    $offset += $pngs[$i].Length
}
foreach ($p in $pngs) { $bw.Write($p) }
$bw.Close()
# The same mark for the window (favicon), with the interface's files (TrafficGenerator.bat serves app\web as is).
[IO.File]::WriteAllBytes((Join-Path $here "web\icon.png"), (New-IconPng 64))

# ---- compile
$sources = @(Get-ChildItem (Join-Path $here "src") -Filter *.cs | ForEach-Object { $_.FullName })
$res = @()
foreach ($f in Get-ChildItem (Join-Path $here "web") -File -Recurse) {
    $name = "web/" + $f.FullName.Substring((Join-Path $here "web").Length + 1).Replace("\", "/")
    $res += "/resource:`"$($f.FullName)`",$name"
}
$cscArgs = @("/nologo", "/target:winexe", "/optimize+", "/platform:anycpu", "/warn:4",
             "/out:`"$Out`"", "/win32icon:`"$ico`"",
             "/r:System.Web.Extensions.dll", "/r:System.Windows.Forms.dll", "/r:System.Core.dll") + $res + ($sources | ForEach-Object { "`"$_`"" })
$rsp = Join-Path $obj "build.rsp"
[IO.File]::WriteAllLines($rsp, $cscArgs)
& $csc "@$rsp"
if ($LASTEXITCODE -ne 0) { Write-Host "Build failed." -ForegroundColor Red; exit 1 }
Write-Host "Built $Out ($([Math]::Round((Get-Item $Out).Length / 1KB)) KB)" -ForegroundColor Green
exit 0
