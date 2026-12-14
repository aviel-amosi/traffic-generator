# Starts the video receiver on the Jetson over SSH and shows its live stats in this window.
# The video itself appears on the Jetson screen. Ctrl+C stops it and prints a summary.
#
#   jetson_receiver.bat                     -> H.264, on the Jetson screen
#   jetson_receiver.bat -Codec h265         -> H.265 video
#   jetson_receiver.bat -Sink fakesink      -> no screen on the Jetson: decode and count only

param(
    [ValidateSet("h264", "h265")] [string]$Codec = "h264",
    [string]$Sink = "nvoverlaysink",
    [string]$JetsonIP = "192.168.1.100",
    [string]$User = "nvidia"
)

# Use the 'jetson' SSH alias (passwordless key) when setup_ssh.bat created it.
$cfg = "$env:USERPROFILE\.ssh\config"
$target = "$User@$JetsonIP"
if ((Test-Path $cfg) -and (Select-String -Path $cfg -Pattern "^\s*Host\s+jetson\s*$" -Quiet)) { $target = "jetson" }

$host.UI.RawUI.WindowTitle = "Jetson video receiver ($target)"
Write-Host "============================================================" -ForegroundColor Cyan
Write-Host " Jetson video receiver - live stats once per second" -ForegroundColor Cyan
Write-Host "   in-Mbps / pkt/s   video arriving at the Jetson"
Write-Host "   lost              video packets that never arrived (should stay +0)"
Write-Host "   reorder           packets that arrived out of order (fixed by the jitter buffer)"
Write-Host "   fps / dec-drop    frames decoded per second / frames the display dropped"
Write-Host "   NIC-fifo          packets the Jetson network card dropped in hardware"
Write-Host "   sock-drop         packets dropped because the receiver was too slow"
Write-Host "   UDP-bufErr+       UDP buffer drops on the Jetson (all programs, e.g. iperf3)"
Write-Host "   eth-rx-Mbps       everything arriving on the cable (video + iperf3 load)"
Write-Host "   CPU / temp        Jetson CPU load and temperature"
Write-Host " Next: run stream_video.bat.  To stop: Ctrl+C (prints a summary)."
Write-Host "============================================================" -ForegroundColor Cyan
Write-Host ""

# Also written to ~/video_stream/logs/jetson_rx_<time>.csv for the app's History - only when the
# Jetson's video_rx.py knows --csv (an older one, not deployed yet, would refuse it).
$csvPart = "A=; B=; if grep -q -- --csv ~/video_stream/video_rx.py; then A=--csv; B=~/video_stream/logs/jetson_rx_" + (Get-Date -Format "yyyy-MM-dd_HHmmss") + ".csv; ls -1 ~/video_stream/logs/jetson_rx_*.csv 2>/dev/null | sort -r | tail -n +100 | xargs -r rm -f; fi; "
ssh -t -o ConnectTimeout=5 -o LogLevel=ERROR $target ($csvPart + "python3 ~/video_stream/video_rx.py --codec $Codec --sink $Sink `$A `$B")
if ($LASTEXITCODE -eq 255) {
    Write-Host ""
    Write-Host "Could not connect to the Jetson. Check the cable (ping $JetsonIP) and run setup_ssh.bat once." -ForegroundColor Red
}
Write-Host ""
Read-Host "Press Enter to close"
