# Prepares a test before start_server.bat starts the iperf3 server on this PC:
#   1. finds the Jetson (management address on the direct cable, or the address of the last profile)
#   2. starts iperf_web on the Jetson if it is not running yet
#   3. opens the page in the Jetson's browser (on its desktop) and in this PC's browser
# Nothing here is required for the test: when a step fails it only warns, and start_server.bat
# starts the iperf3 server anyway.
#
#   start_server.ps1 [-NoBrowser] [-NoPcBrowser] [-UpdateJetson]
#   -NoPcBrowser:  open the page only on the Jetson (TrafficGenerator.exe shows it in its own window)
#   -UpdateJetson: first compare iperf_web on the Jetson with this folder (md5); when it differs, install
#                  this folder's version with deploy_jetson.ps1 -Restart (backup, md5 check, restart).
#                  The app passes it; start_server.bat does not.
# Needs the 'jetson' SSH alias (video_stream\windows\setup_ssh.bat).

param([switch]$NoBrowser, [switch]$NoPcBrowser, [switch]$UpdateJetson)

$here = $PSScriptRoot
$webDir = "Desktop/iperf_gui/jetson_web"   # where deploy_jetson puts iperf_web (relative to the home folder)
$webPort = 8080
$sshBase = @("-o", "BatchMode=yes", "-o", "ConnectTimeout=5", "-o", "LogLevel=ERROR", "-o", "StrictHostKeyChecking=accept-new")

# TrafficGenerator.exe runs this with TG_GUI=1: the output then also carries "##TG {json}" events.
$gui = $env:TG_GUI -eq "1"
if ($gui) { [Console]::OutputEncoding = New-Object Text.UTF8Encoding($false) }
function Emit([string]$type, $data = @{}) {
    if (-not $gui) { return }
    $o = [ordered]@{ type = $type }
    foreach ($k in $data.Keys) { $o[$k] = $data[$k] }
    [Console]::Out.WriteLine("##TG " + (ConvertTo-Json $o -Compress -Depth 6))
}
function Say([string]$msg, [string]$color = "Gray") {
    if ($gui) { Emit "log" @{ c = $color; t = $msg } } else { Write-Host $msg -ForegroundColor $color }
}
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

# -UpdateJetson: the Jetson gets this folder's iperf_web when its files differ (md5).
# Nothing stops the test: when the update fails, the page runs as it was.
function Update-IperfWeb([string]$addr) {
    Emit "update" @{ state = "checking" }
    $files = @(Get-ChildItem (Join-Path (Split-Path $here -Parent) "jetson") -File | Where-Object { $_.Extension -ne ".pyc" })
    $cmd = "cd ~/$webDir 2>/dev/null && md5sum " + (($files | ForEach-Object { "'" + $_.Name + "'" }) -join " ") + " 2>/dev/null"
    $out = & ssh -n @sshBase -o "HostName=$addr" jetson $cmd 2>$null
    if ($LASTEXITCODE -eq 255) {
        Say "  WARN could not compare iperf_web on the Jetson (no SSH)" "Yellow"
        Emit "update" @{ state = "failed"; text = "no SSH" }
        return
    }
    $remote = @{}
    foreach ($l in @($out)) { if ("$l" -match '^([0-9a-f]{32})\s+\*?(.+)$') { $remote[$matches[2].Trim()] = $matches[1] } }
    $diff = @($files | Where-Object { $remote[$_.Name] -ne (Get-FileHash -Algorithm MD5 $_.FullName).Hash.ToLower() } | ForEach-Object { $_.Name })
    if ($diff.Count -eq 0) {
        Say "  iperf_web on the Jetson is the same as this folder" "Green"
        Emit "update" @{ state = "same" }
        return
    }
    Say "  iperf_web on the Jetson differs from this folder ($($diff -join ', ')): installing this folder's version" "Cyan"
    # The restart runs as root on the Jetson: the sudo password comes from the app, or is asked now.
    if ($gui -and -not $env:TG_SUDO) {
        Emit "prompt" @{ kind = "password"; text = "Jetson sudo password (to update iperf_web)" }
        $pw = [Console]::In.ReadLine()
        if (-not $pw) {
            Say "  WARN no sudo password: iperf_web was not updated" "Yellow"
            Emit "update" @{ state = "failed"; text = "no sudo password" }
            return
        }
        $env:TG_SUDO = $pw   # this process and the deploy below only
    }
    Emit "update" @{ state = "updating"; files = $diff }
    $deploy = Join-Path (Split-Path (Split-Path $here -Parent) -Parent) "deploy\deploy_jetson.ps1"
    # deploy_jetson writes "##TG {json}" lines too (TG_GUI is inherited): its log lines are passed on indented.
    $code = 1
    & powershell -NoProfile -ExecutionPolicy Bypass -File $deploy -Tool iperf_web -Restart -NoPause -Address $addr 2>&1 | ForEach-Object {
        $l = "$_"
        if ($l.StartsWith("##TG ")) {
            try { $e = $l.Substring(5) | ConvertFrom-Json } catch { return }
            if ($e.type -eq "log" -and "$($e.t)".Trim()) { Say "    $($e.t)" $(if ($e.c) { $e.c } else { "Gray" }) }
            elseif ($e.type -eq "sudo_failed") { Emit "sudo_failed" @{} }
        } elseif ($l.Trim()) { Say "    $l" }
    }
    $code = $LASTEXITCODE
    if ($code -eq 0) {
        Say "  iperf_web updated and restarted" "Green"
        Emit "update" @{ state = "updated"; files = $diff }
    } else {
        Say "  WARN iperf_web was not updated (see above); the test runs with the Jetson's version" "Yellow"
        Emit "update" @{ state = "failed"; text = "deploy exit $code" }
    }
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
Emit "profile" @{ profile = $name; pcIp = $pcIp; jetsonIp = $jetsonIp }

# ---- 1. find the Jetson
$addr = $null
foreach ($a in $candidates) {
    # Through the modems ping may not pass: then SSH's port answering is enough.
    if ((Test-Ping $a) -or (Test-TcpPort $a 22)) { $addr = $a; break }
}
if (-not $addr) {
    Say "  WARN the Jetson does not answer at $($candidates -join ' or '). Is it on? Was setup_network.bat run?" "Yellow"
    Emit "found" @{ ok = $false; tried = @($candidates) }
} elseif (-not (Get-Command ssh -ErrorAction SilentlyContinue)) {
    Say "  WARN ssh was not found on this PC: start iperf_web on the Jetson by hand (./run_web.sh)." "Yellow"
} else {
    Say "  Jetson found at $addr"
    Emit "found" @{ ok = $true; addr = $addr }
    if ($UpdateJetson) { Update-IperfWeb $addr }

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
        if ("$l" -match '^OK iperf_web') { Emit "iperf_web" @{ ok = $true; text = "$l" } }
        elseif ("$l" -match '^ERROR iperf_web') { Emit "iperf_web" @{ ok = $false; text = "$l" } }
        elseif ("$l" -match '^OK page: Server IP') { Emit "server_ip" @{ ok = $true; ip = $pcIp } }
        elseif ("$l" -match '^OK browser opened') { Emit "jetson_browser" @{ ok = $true; text = "$l" } }
        elseif ("$l" -match '^WARN nobody is logged in') { Emit "jetson_browser" @{ ok = $false; text = "$l" } }
    }
    if ($rc -eq 255) {
        Say "  WARN no SSH connection to the Jetson ($addr). Run video_stream\windows\setup_ssh.bat once." "Yellow"
        Emit "ssh" @{ ok = $false; addr = $addr }
    }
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
    if (-not $NoBrowser -and -not $NoPcBrowser) { Start-Process $page }
    Say "  Page: $page" "Green"
    Emit "page" @{ ok = $true; url = $page; serverIp = $pcIp }
} else {
    Say "  WARN the page does not answer at http://${jetsonIp}:$webPort" "Yellow"
    Emit "page" @{ ok = $false; url = "http://${jetsonIp}:$webPort"; serverIp = $pcIp }
}
Say ""
Say "  In the page (Jetson = Client), Server IP = $pcIp"
Emit "end" @{ code = 0 }
exit 0
