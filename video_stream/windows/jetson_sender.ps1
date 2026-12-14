# Starts the video sender on the Jetson over SSH: the Jetson sends video to this PC.
# Its live stats appear in this window. Start pc_receiver.bat first to see the video.
#
#   jetson_sender.bat                                  -> asks for the source
#   jetson_sender.bat -Source file -Video "C:\v.mp4"   -> a file from this PC (copied to the Jetson once)
#   jetson_sender.bat -Source jetsonfile -JetsonFile /home/nvidia/v.mp4
#   jetson_sender.bat -Source csi -Size 1920x1080 -Fps 30 -Bitrate 8M
#   jetson_sender.bat -Source usb -Device /dev/video0 -UsbFormat mjpeg
#   jetson_sender.bat -Source test                     -> test pattern, no camera or file needed
# File options: -Mode copy (as is) or -Mode encode (hardware re-encode, keyframe every second).

param(
    [ValidateSet("ask", "file", "jetsonfile", "csi", "usb", "test")] [string]$Source = "ask",
    [string]$Video = "",
    [string]$JetsonFile = "",
    [ValidateSet("ask", "copy", "encode")] [string]$Mode = "ask",
    [string]$Bitrate = "4M",
    [ValidateSet("h264", "h265")] [string]$Codec = "h264",
    [string]$Size = "1280x720",
    [int]$Fps = 30,
    [int]$SensorId = 0,
    [string]$Device = "/dev/video0",
    [ValidateSet("raw", "mjpeg")] [string]$UsbFormat = "raw",
    [int]$Dscp = -1,
    [int]$Port = 5004,
    [string]$PcIP = "",
    [switch]$Once,
    [string]$JetsonIP = "192.168.1.100",
    [string]$User = "nvidia"
)

$remoteDir = "video_stream"           # relative to the Jetson home folder
$videoDir = "$remoteDir/videos"

function Stop-Script($msg) {
    Write-Host $msg -ForegroundColor Red
    Read-Host "Press Enter to close"
    exit 1
}

# Single-quote a value for the Jetson shell (video_tx.py expands a leading ~ itself).
function Quote-Sh($s) { return "'" + ($s -replace "'", "'\''") + "'" }

# Use the 'jetson' SSH alias (passwordless key) when setup_ssh.bat created it.
$cfg = "$env:USERPROFILE\.ssh\config"
$target = "$User@$JetsonIP"
if ((Test-Path $cfg) -and (Select-String -Path $cfg -Pattern "^\s*Host\s+jetson\s*$" -Quiet)) { $target = "jetson" }
$sshOpts = @("-o", "ConnectTimeout=5", "-o", "LogLevel=ERROR")

function Invoke-Jetson($cmd) { return & ssh @sshOpts -o BatchMode=yes $target $cmd 2>$null }

if ($null -eq (Invoke-Jetson "test -f ~/$remoteDir/video_tx.py && echo ok")) {
    Stop-Script ("The Jetson cannot be reached, or ~/$remoteDir/video_tx.py is missing there.`n" +
                 "Check the cable (ping $JetsonIP), then run setup_ssh.bat (or deploy\deploy_jetson.bat).")
}

# ---- 1. choose the source ----
if ($Source -eq "ask") {
    Write-Host ""
    Write-Host "What should the Jetson send?" -ForegroundColor Cyan
    Write-Host "  [1] a video file from this PC (copied to the Jetson, then played in a loop)"
    Write-Host "  [2] a video file that is already on the Jetson"
    Write-Host "  [3] CSI camera"
    Write-Host "  [4] USB camera"
    Write-Host "  [5] test pattern (no camera or file needed)"
    $c = Read-Host "Source (1-5, Enter = 1)"
    $Source = switch ($c) { "2" { "jetsonfile" } "3" { "csi" } "4" { "usb" } "5" { "test" } default { "file" } }
}

$txArgs = @()
$isFile = $Source -in @("file", "jetsonfile")

if ($Source -eq "file") {
    if (-not $Video) {
        Add-Type -AssemblyName System.Windows.Forms
        $dlg = New-Object System.Windows.Forms.OpenFileDialog
        $dlg.Title = "Choose the video the Jetson will send"
        $dlg.Filter = "Video files|*.mp4;*.mkv;*.mov;*.avi;*.ts|All files|*.*"
        if ($dlg.ShowDialog() -ne [System.Windows.Forms.DialogResult]::OK) { Stop-Script "No file chosen." }
        $Video = $dlg.FileName
    }
    if (-not (Test-Path -LiteralPath $Video)) { Stop-Script "File not found: $Video" }
    $item = Get-Item -LiteralPath $Video
    # A simple name on the Jetson: no spaces or quotes to trip over.
    $name = ($item.Name -replace "[^A-Za-z0-9._-]", "_")
    $JetsonFile = "$videoDir/$name"
    $remoteSize = Invoke-Jetson "stat -c %s ~/$JetsonFile 2>/dev/null"
    if ("$remoteSize".Trim() -eq "$($item.Length)") {
        Write-Host "Already on the Jetson: ~/$JetsonFile" -ForegroundColor Green
    } else {
        Write-Host ("Copying {0} ({1:N1} MB) to the Jetson: ~/{2}" -f $item.Name, ($item.Length / 1MB), $JetsonFile)
        Invoke-Jetson "mkdir -p ~/$videoDir" | Out-Null
        & scp @sshOpts $item.FullName "${target}:$JetsonFile"
        if ($LASTEXITCODE -ne 0) { Stop-Script "Copy failed." }
    }
    $txArgs += @("--file", (Quote-Sh "~/$JetsonFile"))
}
elseif ($Source -eq "jetsonfile") {
    if (-not $JetsonFile) {
        $list = @(Invoke-Jetson "ls -1 ~/$videoDir 2>/dev/null")
        if ($list.Count -gt 0) {
            Write-Host ""
            Write-Host "Videos in ~/$videoDir on the Jetson:"
            for ($i = 0; $i -lt $list.Count; $i++) { Write-Host ("  [{0}] {1}" -f ($i + 1), $list[$i]) }
        }
        $c = Read-Host "Number from the list, or the full path of a file on the Jetson"
        $n = 0
        if ([int]::TryParse($c, [ref]$n) -and $n -ge 1 -and $n -le $list.Count) {
            $JetsonFile = "~/$videoDir/" + $list[$n - 1]
        } else {
            $JetsonFile = "$c".Trim().Trim('"')
        }
    }
    if (-not $JetsonFile) { Stop-Script "No file chosen." }
    $txArgs += @("--file", (Quote-Sh $JetsonFile))       # video_tx.py expands a leading ~
}
else {
    $txArgs += @("--source", $Source)
    if ($Size -notmatch "^(\d+)x(\d+)$") { Stop-Script "Bad -Size '$Size' (example: 1280x720)." }
    $txArgs += @("--width", $Matches[1], "--height", $Matches[2], "--fps", $Fps)
    if ($Source -eq "csi") { $txArgs += @("--sensor-id", $SensorId) }
    if ($Source -eq "usb") {
        $cams = @(Invoke-Jetson "ls /dev/video* 2>/dev/null")
        if ($cams.Count -eq 0) { Stop-Script "No USB camera on the Jetson (/dev/video* is empty). Plug it in and try again." }
        if ($cams -notcontains $Device) {
            Write-Host "Cameras on the Jetson: $($cams -join ', ')"
            $d = Read-Host "Which one? (Enter = $($cams[0]))"
            $Device = if ($d) { $d.Trim() } else { $cams[0] }
        }
        $txArgs += @("--device", (Quote-Sh $Device), "--usb-format", $UsbFormat)
    }
}

# ---- 2. mode (files only) ----
if ($isFile) {
    if ($Mode -eq "ask") {
        Write-Host ""
        Write-Host "  [1] copy   - send the file as is (H.264/H.265; keyframes as in the file)"
        Write-Host "  [2] encode - re-encode on the Jetson hardware encoder, keyframe every second"
        $c = Read-Host "Mode (1/2, Enter = 1)"
        $Mode = if ($c -eq "2") { "encode" } else { "copy" }
    }
    $txArgs += @("--mode", $Mode)
    if ($Once) { $txArgs += "--once" }
}
if (-not $isFile -or $Mode -eq "encode") { $txArgs += @("--bitrate", $Bitrate, "--codec", $Codec) }
if ($Dscp -ge 0) { $txArgs += @("--dscp", $Dscp) }
if ($PcIP) { $txArgs += @("--host", $PcIP) }
$txArgs += @("--port", $Port)

# ---- 3. run ----
$host.UI.RawUI.WindowTitle = "Jetson video sender ($Source -> this PC, UDP $Port)"
Write-Host ""
Write-Host "============================================================" -ForegroundColor Cyan
Write-Host " Jetson video sender - live stats once per second" -ForegroundColor Cyan
Write-Host "   out-Mbps / pkt/s  video the Jetson sends"
Write-Host "   fps / keyfr       frames / keyframes sent per second"
Write-Host "   loops             how many times the file started over"
Write-Host "   eth-tx-Mbps       everything the Jetson sends on the cable"
Write-Host "   tx-drop           packets the Jetson could not send (should stay +0)"
Write-Host "   CPU / temp        Jetson CPU load and temperature"
Write-Host " The video appears in the pc_receiver.bat window.  To stop: Ctrl+C."
Write-Host "============================================================" -ForegroundColor Cyan
Write-Host ""

# Also written to ~/$remoteDir/logs/jetson_tx_<time>.csv for the app's History - only when the
# Jetson's video_tx.py knows --csv (an older one, not deployed yet, would refuse it).
$csvPart = "A=; B=; if grep -q -- --csv ~/$remoteDir/video_tx.py; then A=--csv; B=~/$remoteDir/logs/jetson_tx_" + (Get-Date -Format "yyyy-MM-dd_HHmmss") + ".csv; ls -1 ~/$remoteDir/logs/jetson_tx_*.csv 2>/dev/null | sort -r | tail -n +100 | xargs -r rm -f; fi; "
ssh -t @sshOpts $target ($csvPart + "python3 ~/$remoteDir/video_tx.py " + ($txArgs -join " ") + " `$A `$B")
if ($LASTEXITCODE -eq 255) {
    Write-Host ""
    Write-Host "Could not connect to the Jetson. Check the cable (ping $JetsonIP) and run setup_ssh.bat once." -ForegroundColor Red
}
Write-Host ""
Read-Host "Press Enter to close"
