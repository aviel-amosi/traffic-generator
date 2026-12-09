# Prepares a test before start_server.bat starts the iperf3 server on this PC:
#   1. finds the Jetson (management address on the direct cable, or the address of the last profile)
#   2. starts iperf_web on the Jetson if it is not running yet
#   3. opens the page in the Jetson's browser (on its desktop) and in this PC's browser
# Nothing here is required for the test: when a step fails it only warns, and start_server.bat
# starts the iperf3 server anyway.
#
#   start_server.ps1 [-NoBrowser]
# Needs the 'jetson' SSH alias (video_stream\windows\setup_ssh.bat).

param([switch]$NoBrowser)

$here = $PSScriptRoot
$webDir = "Desktop/iperf_gui/jetson_web"   # where deploy_jetson puts iperf_web (relative to the home folder)
$webPort = 8080
$sshBase = @("-o", "BatchMode=yes", "-o", "ConnectTimeout=5", "-o", "LogLevel=ERROR", "-o", "StrictHostKeyChecking=accept-new")

function Say([string]$msg, [string]$color = "Gray") { Write-Host $msg -ForegroundColor $color }
function Test-Ping([string]$ip) {
    try { return ((New-Object Net.NetworkInformation.Ping).Send($ip, 1000).Status -eq "Success") } catch { return $false }
}
function Test-TcpPort([string]$ip, [int]$port, [int]$timeout = 2000) {
    $c = New-Object Net.Sockets.TcpClient
    try { $ok = $c.BeginConnect($ip, $port, $null, $null).AsyncWaitHandle.WaitOne($timeout) -and $c.Connected }
    catch { $ok = $false }
    $c.Close()
    return $ok
}

# ---- which addresses: the last profile set by setup_network.bat (LAN when it never ran)
$profiles = Get-Content (Join-Path $here "network_profiles.json") -Raw | ConvertFrom-Json
$name = "lan"
$lastRun = Join-Path $here "last_run.json"
if (Test-Path $lastRun) {
    try { $n = (Get-Content $lastRun -Raw | ConvertFrom-Json).profile; if ($n -and $profiles.profiles.$n) { $name = $n } } catch {}
}
$prof = $profiles.profiles.$name
$mgmt = $profiles.management.jetson
$pcIp = $prof.pc.ip          # the page's Server IP when the Jetson is the client
$jetsonIp = $prof.jetson.ip
# RF: this PC reaches the Jetson at the ADT's radio address (the ADT passes everything on to the Jetson).
if ($prof.move_cables -and $prof.PSObject.Properties["adt_radio_ip"] -and $prof.adt_radio_ip) { $jetsonIp = $prof.adt_radio_ip }
# In RF the cables are on the modems and the management address does not answer: try the radio first.
$candidates = if ($prof.move_cables) { @($jetsonIp, $mgmt) } else { @($mgmt, $jetsonIp) }

Say "Profile: $($name.ToUpper()) (from the last setup_network run)" "Cyan"

# ---- 1. find the Jetson
$addr = $null
foreach ($a in $candidates) {
    # Through the modems ping may not pass: then SSH's port answering is enough.
    if ((Test-Ping $a) -or (Test-TcpPort $a 22)) { $addr = $a; break }
}
if (-not $addr) {
    Say "  WARN the Jetson does not answer at $($candidates -join ' or '). Is it on? Was setup_network.bat run?" "Yellow"
} elseif (-not (Get-Command ssh -ErrorAction SilentlyContinue)) {
    Say "  WARN ssh was not found on this PC: start iperf_web on the Jetson by hand (./run_web.sh)." "Yellow"
} else {
    Say "  Jetson found at $addr"

    # ---- 2 + 3 on the Jetson: start iperf_web if needed, open the browser on its desktop
    $browser = if ($NoBrowser) { "no" } else { "yes" }
    $remote = @"
D=`$HOME/$webDir
up() { ss -ltn 2>/dev/null | grep -q ':$webPort ' ; }
if up; then
    echo 'OK iperf_web is already running'
else
    if [ ! -x "`$D/run_web.sh" ]; then echo "ERROR iperf_web is not installed in `$D (run deploy_jetson)"; exit 3; fi
    # One simple command (run_web.sh does its own cd): a 'cd && ...' list would leave a subshell
    # holding the SSH session's output open, and ssh would not return.
    setsid nohup "`$D/run_web.sh" > /tmp/iperf_web.log 2>&1 < /dev/null &
    for i in `$(seq 1 30); do up && break; sleep 0.5; done
    if up; then echo 'OK iperf_web started'; else echo 'ERROR iperf_web did not start:'; tail -n 5 /tmp/iperf_web.log; exit 4; fi
fi
# The page's Server IP = this PC's address in the profile (before the browser opens, so the page shows it).
python3 - <<'PYEOF'
import json, urllib.request
try:
    rq = urllib.request.Request("http://localhost:$webPort/api/params", data=json.dumps({"host": "$pcIp"}).encode(),
                                headers={"Content-Type": "application/json"})
    urllib.request.urlopen(rq, timeout=5).read()
    print("OK page: Server IP = $pcIp")
except Exception as e:
    print("WARN could not set the page's Server IP (%s) - an older iperf_web? Run deploy_jetson" % e)
PYEOF
[ "$browser" = yes ] || exit 0
DISP=`$(who | awk -v u="`$(id -un)" '`$1==u && `$2 ~ /^:[0-9]+`$/ {print `$2; exit}')
if [ -z "`$DISP" ]; then echo "WARN nobody is logged in to the Jetson's desktop as `$(id -un): no browser opened there"; exit 0; fi
XA=/run/user/`$(id -u)/gdm/Xauthority
[ -f "`$XA" ] || XA=`$HOME/.Xauthority
DISPLAY=`$DISP XAUTHORITY=`$XA setsid nohup chromium-browser http://localhost:$webPort > /dev/null 2>&1 < /dev/null &
echo "OK browser opened on the Jetson's screen (`$DISP)"
"@
    # Sent as base64: no quoting through ssh and PowerShell, and no Windows line endings.
    $b64 = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes(($remote -replace "`r", "")))
    $out = & ssh -n @sshBase -o "HostName=$addr" jetson "echo $b64 | base64 -d | bash" 2>&1
    $rc = $LASTEXITCODE
    foreach ($l in @($out)) {
        $color = if ("$l" -match '^ERROR') { "Red" } elseif ("$l" -match '^WARN') { "Yellow" } else { "Gray" }
        Say "  $l" $color
    }
    if ($rc -eq 255) { Say "  WARN no SSH connection to the Jetson ($addr). Run video_stream\windows\setup_ssh.bat once." "Yellow" }
}

# ---- 3. the page on this PC: the profile's address, or the management address when only it answers
$page = $null
foreach ($a in @($jetsonIp, $mgmt)) {
    if (Test-TcpPort $a $webPort) { $page = "http://${a}:$webPort"; break }
}
if ($page) {
    # Also from here (e.g. when there is no SSH): the page's Server IP = this PC's address in the profile.
    try {
        $body = ConvertTo-Json @{ host = $pcIp } -Compress
        Invoke-RestMethod -Method Post -Uri "$page/api/params" -ContentType "application/json" -Body $body -TimeoutSec 5 | Out-Null
    } catch {
        Say "  WARN could not set the page's Server IP to $pcIp - set it in the page (an older iperf_web? run deploy_jetson)" "Yellow"
    }
    if (-not $NoBrowser) { Start-Process $page }
    Say "  Page: $page" "Green"
} else {
    Say "  WARN the page does not answer at http://${jetsonIp}:$webPort" "Yellow"
}
Say ""
Say "  In the page (Jetson = Client), Server IP = $pcIp"
exit 0
