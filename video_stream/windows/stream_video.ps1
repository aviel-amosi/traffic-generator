# Streams a video file from this PC to the Jetson as MPEG-TS inside RTP (UDP port 5004).
# Start the receiver first (jetson_receiver.bat), then run stream_video.bat.
#
#   stream_video.bat                                   -> asks for the file and the mode
#   stream_video.bat -Video "C:\v.mp4" -Mode copy      -> send as is (no re-encoding)
#   stream_video.bat -Video "C:\v.mp4" -Mode gop1      -> re-encode, keyframe every second
#   stream_video.bat -Video "C:\v.mp4" -Mode copy -Dscp 46   -> mark packets with DSCP 46 (EF)

param(
    [string]$Video = "",
    [ValidateSet("ask", "copy", "gop1")] [string]$Mode = "ask",
    [string]$JetsonIP = "192.168.1.100",
    [int]$Port = 5004,
    [string]$Bitrate = "800k",
    [int]$Dscp = -1,
    [switch]$Once
)

function Stop-Script($msg) {
    Write-Host $msg -ForegroundColor Red
    Read-Host "Press Enter to close"
    exit 1
}

# ---- 1. find ffmpeg / ffprobe ----
function Find-Tool($name) {
    # tools\ffmpeg in this folder first (no internet needed), then PATH, then where winget puts it
    $local = Join-Path $PSScriptRoot "..\..\tools\ffmpeg\$name.exe"
    if (Test-Path $local) { return (Resolve-Path $local).Path }
    $cmd = Get-Command $name -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    $hit = Get-ChildItem "$env:LOCALAPPDATA\Microsoft\WinGet\Packages\Gyan.FFmpeg*" -Recurse -Filter "$name.exe" -ErrorAction SilentlyContinue |
           Select-Object -First 1
    if ($hit) { return $hit.FullName }
    return $null
}
$ffmpeg = Find-Tool "ffmpeg"
$ffprobe = Find-Tool "ffprobe"
if (-not $ffmpeg) {
    Stop-Script ("ffmpeg was not found. Copy the tools\ffmpeg folder from a PC that has it,`n" +
                 "or install it (needs internet) with:  winget install --id Gyan.FFmpeg -e")
}

# ---- 2. choose the video ----
if (-not $Video) {
    Add-Type -AssemblyName System.Windows.Forms
    $dlg = New-Object System.Windows.Forms.OpenFileDialog
    $dlg.Title = "Choose the video to stream to the Jetson"
    $dlg.Filter = "Video files|*.mp4;*.mkv;*.mov;*.avi;*.ts|All files|*.*"
    if ($dlg.ShowDialog() -ne [System.Windows.Forms.DialogResult]::OK) { Stop-Script "No file chosen." }
    $Video = $dlg.FileName
}
if (-not (Test-Path -LiteralPath $Video)) { Stop-Script "File not found: $Video" }

# ---- 3. look at the video ----
$codec = ""
if ($ffprobe) {
    $info = & $ffprobe -v error -select_streams v:0 -show_entries stream=codec_name,width,height,avg_frame_rate,bit_rate -of default=nw=1 "$Video" 2>$null
    $codec = (($info | Where-Object { $_ -like "codec_name=*" }) -replace "codec_name=", "")
    Write-Host ""
    Write-Host "Video: $Video" -ForegroundColor Cyan
    $info | ForEach-Object { Write-Host "  $_" }
}

# ---- 4. choose the mode ----
if ($Mode -eq "ask") {
    Write-Host ""
    Write-Host "  [1] copy - send the video as is (low CPU, keyframes as in the file)"
    Write-Host "  [2] gop1 - re-encode to H.264 with a keyframe every second (recovers faster from loss)"
    $c = Read-Host "Mode (1/2, Enter = 1)"
    $Mode = if ($c -eq "2") { "gop1" } else { "copy" }
}
if ($Mode -eq "copy" -and $codec -and $codec -notin @("h264", "hevc")) {
    Write-Host "The video is '$codec', which the Jetson decoder pipeline does not take. Switching to gop1 (re-encode to H.264)." -ForegroundColor Yellow
    $Mode = "gop1"
}
if ($Mode -eq "copy" -and $codec -eq "hevc") {
    Write-Host "The video is H.265: start the receiver with  jetson_receiver.bat -Codec h265" -ForegroundColor Yellow
}

# ---- 5. build the ffmpeg command ----
# RTP (not plain UDP): every packet gets a sequence number, so the Jetson can
# put out-of-order packets back in order and count real loss. 1328 = 12 RTP + 7 x 188 TS.
$url = "rtp://${JetsonIP}:${Port}?pkt_size=1328"
if ($Dscp -ge 0) { $url += "&dscp=$Dscp" }

$ffArgs = @("-hide_banner", "-loglevel", "warning", "-stats", "-re")
if (-not $Once) { $ffArgs += @("-stream_loop", "-1") }
$ffArgs += @("-i", $Video, "-an")
if ($Mode -eq "copy") {
    $ffArgs += @("-c", "copy")
} else {
    $ffArgs += @("-c:v", "libx264", "-preset", "veryfast", "-tune", "zerolatency",
                 "-sc_threshold", "0", "-force_key_frames", "expr:gte(t,n_forced*1)",
                 "-b:v", $Bitrate, "-maxrate", $Bitrate, "-bufsize", $Bitrate)
}
$ffArgs += @("-f", "rtp_mpegts", $url)

$host.UI.RawUI.WindowTitle = "Video stream -> $JetsonIP`:$Port ($Mode)"
Write-Host ""
Write-Host "============================================================" -ForegroundColor Cyan
Write-Host " Sending to $url   mode: $Mode" -ForegroundColor Cyan
Write-Host " The live line below shows:" -ForegroundColor Cyan
Write-Host "   fps      frames sent per second (should match the video)"
Write-Host "   bitrate  video bitrate being sent"
Write-Host "   speed    1x = real time. Below 1x the PC cannot keep up"
Write-Host " To stop: Ctrl+C or close this window."
Write-Host "============================================================" -ForegroundColor Cyan
Write-Host ""

& $ffmpeg @ffArgs
Write-Host ""
Write-Host "Stream stopped."
Read-Host "Press Enter to close"
