# Receives the video the Jetson sends (jetson_sender.bat) and shows it in a window on this PC.
# This window shows live stats once per second. Ctrl+C stops it and prints a summary.
#
#   pc_receiver.bat              -> video window + stats
#   pc_receiver.bat -NoVideo     -> stats only (no window)

param(
    [int]$Port = 5004,
    [switch]$NoVideo
)

function Stop-Script($msg) {
    Write-Host $msg -ForegroundColor Red
    Read-Host "Press Enter to close"
    exit 1
}

# ---- 1. Python and ffplay ----
$python = $null
foreach ($name in @("python", "py")) {
    $cmd = Get-Command $name -ErrorAction SilentlyContinue
    if ($cmd -and $cmd.Source -notlike "*\WindowsApps\*") { $python = $cmd.Source; break }
}
if (-not $python) {
    Stop-Script ("Python 3 was not found. Install it once with:`n" +
                 "  winget install --id Python.Python.3.12 -e")
}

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
$ffplay = Find-Tool "ffplay"
if (-not $ffplay -and -not $NoVideo) {
    Stop-Script ("ffplay was not found. It is not in tools\ffmpeg (kept small: the app does not need it).`n" +
                 "Install it (needs internet) with:  winget install --id Gyan.FFmpeg -e`n" +
                 "or put ffplay.exe from an ffmpeg build into tools\ffmpeg. -NoVideo works without it.")
}

# ---- 2. firewall: the Jetson's packets must be allowed in ----
$ruleName = "video_stream UDP $Port"
$rule = Get-NetFirewallRule -DisplayName $ruleName -ErrorAction SilentlyContinue | Where-Object { $_.Enabled -eq "True" }
if (-not $rule) {
    Write-Host ""
    Write-Host "The Windows firewall has no rule for the video yet (UDP port $Port, inbound)." -ForegroundColor Yellow
    Write-Host "Without it the video from the Jetson is blocked and this window shows NO INPUT."
    $ans = Read-Host "Add the rule now? It asks for administrator rights once. (Y/N)"
    if ($ans -match "^[Yy]") {
        $cmdText = "New-NetFirewallRule -DisplayName '$ruleName' -Direction Inbound -Protocol UDP -LocalPort $Port -Action Allow -Profile Any | Out-Null"
        try {
            Start-Process powershell -Verb RunAs -Wait -WindowStyle Hidden -ArgumentList @("-NoProfile", "-Command", $cmdText)
        } catch {
            Write-Host "  Not added (administrator rights were refused)." -ForegroundColor Red
        }
        if (Get-NetFirewallRule -DisplayName $ruleName -ErrorAction SilentlyContinue) {
            Write-Host "  Rule added." -ForegroundColor Green
        } else {
            Write-Host "  The rule is still missing. iperf_web\windows\setup_network.bat also adds it." -ForegroundColor Yellow
        }
    }
}

# A 'Block' rule for this python.exe wins over any 'Allow' rule.
$blocked = Get-NetFirewallApplicationFilter -Program $python -ErrorAction SilentlyContinue |
           Get-NetFirewallRule -ErrorAction SilentlyContinue |
           Where-Object { $_.Direction -eq "Inbound" -and $_.Action -eq "Block" -and $_.Enabled -eq "True" }
if ($blocked) {
    Write-Host ""
    Write-Host "Warning: the firewall has a Block rule for $python ('$($blocked[0].DisplayName)')." -ForegroundColor Yellow
    Write-Host "It may block the video. Remove it in 'Windows Defender Firewall with Advanced Security'." -ForegroundColor Yellow
}

# ---- 3. run ----
$host.UI.RawUI.WindowTitle = "Video receiver - from the Jetson (UDP $Port)"
Write-Host ""
Write-Host "============================================================" -ForegroundColor Cyan
Write-Host " Video from the Jetson - live stats once per second" -ForegroundColor Cyan
Write-Host "   in-Mbps / pkt/s   video arriving at this PC"
Write-Host "   lost              video packets that never arrived (should stay +0)"
Write-Host "   reorder           packets that arrived out of order"
Write-Host "   fps / keyfr       video frames / keyframes arriving per second"
Write-Host "   video             the video window: on, closed or off"
Write-Host " Next: run jetson_sender.bat.  To stop: Ctrl+C (prints a summary)."
Write-Host "============================================================" -ForegroundColor Cyan
Write-Host ""

# Each run is also written to logs\pc_rx_<time>.csv (per second + summary): the app's History shows it.
$logDir = Join-Path $PSScriptRoot "logs"
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
Get-ChildItem $logDir -Filter "pc_rx_*.csv" | Sort-Object Name -Descending | Select-Object -Skip 100 | Remove-Item -ErrorAction SilentlyContinue
$csv = Join-Path $logDir ("pc_rx_" + (Get-Date -Format "yyyy-MM-dd_HHmmss") + ".csv")
$rxArgs = @("$PSScriptRoot\pc_video_rx.py", "--port", $Port, "--csv", $csv)
if ($NoVideo) { $rxArgs += "--no-video" } else { $rxArgs += @("--ffplay", $ffplay) }
& $python @rxArgs
Write-Host ""
Read-Host "Press Enter to close"
