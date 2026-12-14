# Network setup for the tests between this PC and the Jetson. Every run has the same steps:
#   1. Connect   find the Jetson over the direct cable (management address, or the old LAN address)
#   2. Exchange  read the state of both sides
#   3. Decide    LAN, RF, or the same as the last run
#   4. Apply     set EXACTLY the chosen profile on both sides (leftovers of other profiles are removed)
#   5. Verify    ping, path -> PASS / FAIL, saved in last_run.json (the path MTU is only measured)
#                RF: PC -> GDT, Jetson -> ADT, PC -> Jetson, Jetson -> PC. The Jetson's part comes from
#                rf_probe.py, which reports to this PC over UDP (traffic the Jetson starts is not NATed).
# The MTU is not set anywhere: each side keeps its own (normally 1500).
# The addresses of each profile are in network_profiles.json.
# Firewall rules on this PC: iperf3 port 5201 (TCP+UDP), ping, video from the Jetson (UDP 5004) and
# the Jetson's RF probe reports (UDP 5299).
#
#   setup_network.bat                  interactive
#   setup_network.bat -Profile lan     no menu (lan, rf or last)
#   setup_network.bat -DryRun          steps 1-3 only: show what would change, change nothing
#
# Needs the 'jetson' SSH alias (video_stream\windows\setup_ssh.bat). Without it, only this PC is set
# up for LAN, like before. Asks for administrator rights (UAC) and for the Jetson's sudo password.

param(
    [ValidateSet("", "lan", "rf", "last")] [string]$Profile = "",
    [string]$IP = "",          # overrides for the lan profile (options of the older version)
    [int]$Prefix = 0,
    [string]$JetsonIP = "",
    [int]$Port = 5201,
    [int]$VideoPort = 5004,
    [int]$ProbePort = 5299,
    [switch]$NoPause,
    [switch]$DryRun,
    [string]$WorkerRequest = ""   # internal: the elevated part that changes this PC's settings
)

# ====================================================================== elevated worker
if ($WorkerRequest) {
    $res = [ordered]@{ ok = $false; log = @(); error = "" }
    try {
        $req = Get-Content $WorkerRequest -Raw | ConvertFrom-Json
        $idx = [int]$req.ifIndex
        Set-NetIPInterface -InterfaceIndex $idx -AddressFamily IPv4 -Dhcp Disabled -ErrorAction Stop

        $want = @($req.addresses | ForEach-Object { "$($_.ip)/$($_.prefix)" })
        foreach ($a in @(Get-NetIPAddress -InterfaceIndex $idx -AddressFamily IPv4 -ErrorAction SilentlyContinue)) {
            $t = "$($a.IPAddress)/$($a.PrefixLength)"
            if ($want -notcontains $t) {
                Remove-NetIPAddress -InterfaceIndex $idx -IPAddress $a.IPAddress -Confirm:$false -ErrorAction Stop
                $res.log += "removed address $t"
            }
        }
        $have = @(Get-NetIPAddress -InterfaceIndex $idx -AddressFamily IPv4 -ErrorAction SilentlyContinue |
                  ForEach-Object { "$($_.IPAddress)/$($_.PrefixLength)" })
        foreach ($w in $req.addresses) {
            if ($have -notcontains "$($w.ip)/$($w.prefix)") {
                New-NetIPAddress -InterfaceIndex $idx -IPAddress $w.ip -PrefixLength $w.prefix -ErrorAction Stop | Out-Null
                $res.log += "added address $($w.ip)/$($w.prefix)"
            }
        }

        $wantR = @($req.routes | ForEach-Object { "$($_.to)|$($_.via)" })
        foreach ($r in @(Get-NetRoute -InterfaceIndex $idx -AddressFamily IPv4 -ErrorAction SilentlyContinue |
                         Where-Object { $_.NextHop -ne "0.0.0.0" })) {
            if ($wantR -notcontains "$($r.DestinationPrefix)|$($r.NextHop)") {
                Remove-NetRoute -InterfaceIndex $idx -DestinationPrefix $r.DestinationPrefix -NextHop $r.NextHop -Confirm:$false -ErrorAction Stop
                $res.log += "removed route $($r.DestinationPrefix) via $($r.NextHop)"
            }
        }
        foreach ($w in $req.routes) {
            $exists = Get-NetRoute -InterfaceIndex $idx -DestinationPrefix $w.to -ErrorAction SilentlyContinue |
                      Where-Object { $_.NextHop -eq $w.via }
            if (-not $exists) {
                New-NetRoute -InterfaceIndex $idx -DestinationPrefix $w.to -NextHop $w.via -ErrorAction Stop | Out-Null
                $res.log += "added route $($w.to) via $($w.via)"
            }
        }

        try {
            foreach ($proto in @("TCP", "UDP")) {
                $name = "iperf3 $proto $($req.port)"
                Get-NetFirewallRule -DisplayName $name -ErrorAction SilentlyContinue | Remove-NetFirewallRule
                New-NetFirewallRule -DisplayName $name -Direction Inbound -Protocol $proto -LocalPort $req.port `
                    -Action Allow -Profile Any -ErrorAction Stop | Out-Null
            }
            # video_stream: the Jetson sends video to this PC (jetson_sender.bat -> pc_receiver.bat)
            $name = "video_stream UDP $($req.videoPort)"
            Get-NetFirewallRule -DisplayName $name -ErrorAction SilentlyContinue | Remove-NetFirewallRule
            New-NetFirewallRule -DisplayName $name -Direction Inbound -Protocol UDP -LocalPort $req.videoPort `
                -Action Allow -Profile Any -ErrorAction Stop | Out-Null
            # setup_network: the Jetson's RF probe reports to this PC (step 5 of the RF profile)
            $name = "setup_network probe UDP $($req.probePort)"
            Get-NetFirewallRule -DisplayName $name -ErrorAction SilentlyContinue | Remove-NetFirewallRule
            New-NetFirewallRule -DisplayName $name -Direction Inbound -Protocol UDP -LocalPort $req.probePort `
                -Action Allow -Profile Any -ErrorAction Stop | Out-Null
            $name = "iperf3 ping (ICMPv4)"
            Get-NetFirewallRule -DisplayName $name -ErrorAction SilentlyContinue | Remove-NetFirewallRule
            New-NetFirewallRule -DisplayName $name -Direction Inbound -Protocol ICMPv4 -IcmpType 8 `
                -Action Allow -Profile Any -ErrorAction Stop | Out-Null
            $res.log += "firewall: port $($req.port) TCP+UDP, video UDP $($req.videoPort), probe UDP $($req.probePort) and ping allowed"
        } catch {
            $res.log += "WARN firewall: " + $_.Exception.Message + " (a company policy may manage the firewall)"
        }
        $res.ok = $true
    } catch {
        $res.error = $_.Exception.Message
    }
    $res | ConvertTo-Json -Depth 4 | Set-Content -Path ($WorkerRequest + ".result") -Encoding UTF8
    exit 0
}

# ====================================================================== helpers
$here = $PSScriptRoot
$profilesFile = Join-Path $here "network_profiles.json"
$lastRunFile = Join-Path $here "last_run.json"
$jetsonScript = Join-Path (Split-Path $here -Parent) "jetson\setup_network.sh"
$remoteScript = ".deploy_tools/setup_network.sh"
$jetsonProbe = Join-Path (Split-Path $here -Parent) "jetson/rf_probe.py"
$remoteProbe = ".deploy_tools/rf_probe.py"
$sshBase = @("-o", "BatchMode=yes", "-o", "ConnectTimeout=5", "-o", "LogLevel=ERROR", "-o", "StrictHostKeyChecking=accept-new")

# Every run writes a log: logs\setup_network_<date>_<time>.log (the newest 50 are kept).
$logDir = Join-Path $here "logs"
$script:logFile = $null
function Write-Log([string]$msg) {
    if ($script:logFile) {
        [IO.File]::AppendAllText($script:logFile, (Get-Date).ToString("HH:mm:ss ") + $msg + "`r`n", (New-Object Text.UTF8Encoding($false)))
    }
}
# TrafficGenerator.exe runs this script with TG_GUI=1: the output then also carries machine-readable
# events ("##TG {json}" lines), and the questions are answered through stdin. Without it nothing changes.
$gui = $env:TG_GUI -eq "1"
if ($gui) {
    [Console]::OutputEncoding = New-Object Text.UTF8Encoding($false)
    [Console]::InputEncoding = New-Object Text.UTF8Encoding($false)
}
function Emit([string]$type, $data = @{}) {
    if (-not $gui) { return }
    $o = [ordered]@{ type = $type }
    foreach ($k in $data.Keys) { $o[$k] = $data[$k] }
    [Console]::Out.WriteLine("##TG " + (ConvertTo-Json $o -Compress -Depth 8))
}
function Say([string]$msg, [string]$color = "Gray") {
    if ($gui) { Emit "log" @{ c = $color; t = $msg } } else { Write-Host $msg -ForegroundColor $color }
    Write-Log $msg
}
# Read-Host that also writes the question and the answer to the log.
# With TG_GUI the question goes to the app as a "prompt" event (kind: text, yesno, choice, cables).
function Read-Answer([string]$prompt, [string]$kind = "text", $extra = @{}) {
    if ($gui) {
        $d = @{ kind = $kind; text = $prompt.Trim() }
        foreach ($k in $extra.Keys) { $d[$k] = $extra[$k] }
        Emit "prompt" $d
        $a = [Console]::In.ReadLine()
        if ($null -eq $a) { $a = "" }
    } else {
        $a = Read-Host $prompt
    }
    Write-Log "$($prompt.Trim()): [$a]"
    return $a
}
function Step([string]$msg) {
    Say ""; Say $msg "Cyan"
    if ($msg -match '^\[(\d+)/(\d+)\]\s*(.*)$') { Emit "step" @{ n = [int]$matches[1]; of = [int]$matches[2]; title = $matches[3] } }
}
function Finish([int]$code) {
    Say ""
    Emit "end" @{ code = $code; log = "$script:logFile" }
    if ($script:logFile -and -not $gui) { Write-Host "Log: $script:logFile" -ForegroundColor DarkGray }
    if (-not $NoPause) { Read-Host "Press Enter to close" | Out-Null }
    exit $code
}
function Fail([string]$msg) { Say $msg "Red"; Finish 1 }
function Read-YesNo([string]$q) { return ((Read-Answer "$q (Y/N)" "yesno") -match "^[Yy]") }

function ConvertTo-UInt32([string]$ip) {
    $b = ([Net.IPAddress]::Parse($ip)).GetAddressBytes()
    [Array]::Reverse($b)
    return [BitConverter]::ToUInt32($b, 0)
}
# True when the two subnets (ip/prefix) overlap.
function Test-Overlap([string]$a, [string]$b) {
    $ia, $pa = $a -split "/"; $ib, $pb = $b -split "/"
    $p = [Math]::Min([int]$pa, [int]$pb)
    $mask = [uint32]([Math]::Pow(2, 32) - [Math]::Pow(2, 32 - $p))
    return (((ConvertTo-UInt32 $ia) -band $mask) -eq ((ConvertTo-UInt32 $ib) -band $mask))
}

# The data of this script's pings is a fixed pattern: the Jetson's RF probe tells them apart from the pings
# of other computers by it, whatever address the modems translate them to.
$pingMark = [Text.Encoding]::ASCII.GetBytes("setup_network!")
function Send-Ping([string]$ip, [int]$size = 32, [int]$timeout = 1000, [int]$ttl = 64, [bool]$df = $false) {
    $p = New-Object System.Net.NetworkInformation.Ping
    $opt = New-Object System.Net.NetworkInformation.PingOptions($ttl, $df)
    $buf = New-Object byte[] $size
    for ($i = 0; $i -lt $size; $i++) { $buf[$i] = $pingMark[$i % $pingMark.Length] }
    try { return $p.Send($ip, $timeout, $buf, $opt) } catch { return $null }
}
function Test-Ping([string]$ip, [int]$tries = 2, [int]$timeout = 1000, [int]$size = 32, [bool]$df = $false) {
    for ($i = 0; $i -lt $tries; $i++) {
        $r = Send-Ping $ip $size $timeout 64 $df
        if ($r -and $r.Status -eq "Success") { return $true }
    }
    return $false
}
# Largest IP packet that reaches $ip without fragmentation (0 when even small packets fail).
function Get-PathMtu([string]$ip, [int]$timeout) {
    if (Test-Ping $ip 2 $timeout 1472 $true) { return 1500 }
    $lo = 548; $hi = 1471
    if (-not (Test-Ping $ip 2 $timeout $lo $true)) { return 0 }
    while ($lo -lt $hi) {
        $mid = [int][Math]::Ceiling(($lo + $hi) / 2)
        if (Test-Ping $ip 2 $timeout $mid $true) { $lo = $mid } else { $hi = $mid - 1 }
    }
    return $lo + 28
}
function Get-Hops([string]$ip, [int]$max, [int]$timeout) {
    $hops = @()
    for ($ttl = 1; $ttl -le $max; $ttl++) {
        $r = Send-Ping $ip 32 $timeout $ttl
        if (-not $r -or $r.Status -eq "TimedOut") { $hops += "*"; continue }
        $hops += $r.Address.ToString()
        if ($r.Status -eq "Success") { break }
    }
    return $hops
}
function Test-TcpPort([string]$ip, [int]$port, [int]$timeout = 2000) {
    $c = New-Object Net.Sockets.TcpClient
    try { $ok = $c.BeginConnect($ip, $port, $null, $null).AsyncWaitHandle.WaitOne($timeout) -and $c.Connected }
    catch { $ok = $false }
    $c.Close()
    return $ok
}

# -n: ssh must not read this console. After the interactive "ssh -t" of the apply step, a plain ssh that
# reads the console can hang after the remote command has finished (Windows OpenSSH).
function Invoke-Jetson([string]$addr, [string]$cmd) {
    $out = & ssh -n @sshBase -o "HostName=$addr" jetson $cmd 2>$null
    return @($out)
}
function Copy-JetsonScript([string]$addr) {
    & ssh -n @sshBase -o "HostName=$addr" jetson "mkdir -p .deploy_tools" 2>$null
    if ($LASTEXITCODE -ne 0) { return $false }
    & scp -q @sshBase -o "HostName=$addr" $jetsonScript "jetson:$remoteScript" 2>$null
    if ($LASTEXITCODE -ne 0) { return $false }
    & scp -q @sshBase -o "HostName=$addr" $jetsonProbe "jetson:$remoteProbe" 2>$null
    if ($LASTEXITCODE -ne 0) { return $false }
    & ssh -n @sshBase -o "HostName=$addr" jetson "sed -i 's/\r$//' $remoteScript $remoteProbe" 2>$null
    return ($LASTEXITCODE -eq 0)
}
function Read-JetsonInfo([string]$addr) {
    $i = @{ addr = @(); route = @(); other = @(); default = @() }
    $lines = Invoke-Jetson $addr "bash $remoteScript --info"
    Write-Log "Jetson state ($addr):"
    $lines | ForEach-Object { Write-Log "    $_" }
    foreach ($l in $lines) {
        if ($l -match '^INFO (\S+) ?(.*)$') {
            $k = $matches[1]; $v = $matches[2].Trim()
            if ($i.ContainsKey($k) -and $i[$k] -is [array]) { $i[$k] += $v } else { $i[$k] = $v }
        }
    }
    return $i
}
# Runs the Jetson part of a profile. sudo asks for the password in this window.
function Set-JetsonProfile([string]$addr, [string]$name, $prof) {
    $a = @("--apply", "--profile", $name, "--ip", "$($prof.jetson.ip)/$($prof.jetson.prefix)",
           "--mgmt", "$mgmtJetson/$mgmtPrefix", "--time", [DateTimeOffset]::UtcNow.ToUnixTimeSeconds())
    foreach ($r in @($prof.jetson.routes)) { if ($r) { $a += @("--route", "$($r.to),$($r.via)") } }
    # Cables on the modems: the Jetson reports by itself in step 5 (rf_probe.py -> UDP to this PC).
    $jsGw = Get-Gateway $prof.jetson
    if ($prof.move_cables -and $jsGw) { $a += @("--probe", "$($prof.pc.ip),$($jsGw.via),$ProbePort") }
    if ($gui) {
        $code = Invoke-JetsonSudo $addr ("bash $remoteScript " + ($a -join " "))
        if ($null -eq $code) { return $false }
    } else {
        Say "  Jetson ($addr): type the Jetson password for sudo if asked." "Yellow"
        # Start-Process keeps ssh attached to this console: the sudo prompt and the Jetson's output are
        # shown, and its exit code is not mixed into this function's return value.
        $remote = "sudo bash $remoteScript " + ($a -join " ")
        $p = Start-Process ssh -NoNewWindow -Wait -PassThru -ArgumentList @(
            "-t", "-o", "ConnectTimeout=5", "-o", "LogLevel=ERROR", "-o", "StrictHostKeyChecking=accept-new",
            "-o", "HostName=$addr", "jetson", "`"$remote`"")
        $code = $p.ExitCode
    }
    $cut = ($code -eq 255)
    $from = $addr
    if ($code -eq 255) {
        # If the Jetson's link restarts during the apply, this SSH session is cut. The apply keeps running
        # on the Jetson (setup_network.sh detaches it) and writes its exit code to a file: read that.
        Write-Log "Jetson apply ($addr): SSH connection lost (exit code 255), waiting for the result file."
        Say "  The connection to the Jetson dropped (its link restarted). Waiting for the result ..." "Yellow"
        $code = $null
        $deadline = (Get-Date).AddSeconds(90)
        while ($null -eq $code -and (Get-Date) -lt $deadline) {
            foreach ($a in @($addr, $mgmtJetson | Select-Object -Unique)) {
                if (-not (Test-Ping $a 1 1000)) { continue }
                $rc = @(Invoke-Jetson $a "cat ~/.setup_network_apply.rc 2>/dev/null") | Select-Object -First 1
                if ("$rc" -match '^\d+$') { $code = [int]$rc; $from = $a; break }
            }
            if ($null -eq $code) { Start-Sleep -Seconds 2 }
        }
        if ($null -eq $code) { $code = 255; Say "  No result from the Jetson after 90 seconds." "Red" }
    }
    Write-Log "Jetson apply ($from), exit code $code. Jetson output:"
    $out = @(Invoke-Jetson $from "cat ~/.setup_network_apply.log")
    $out | ForEach-Object { Write-Log "    $_" }
    # After a cut the rest of the output was not shown: show all of it now.
    if ($cut) { $out | ForEach-Object { if ($gui) { Emit "log" @{ c = "Gray"; t = "    $_" } } else { Write-Host "    $_" } } }
    return ($code -eq 0)
}
# TG_GUI only: runs "sudo -S <cmd>" on the Jetson without a terminal. The password comes from TG_SUDO
# (set by the app for this process only), or is asked from the app. It is written raw with "\n": a
# PowerShell pipe would add "\r" and sudo would take it as part of the password. Never logged.
# Returns the exit code, or $null when no password was given.
function Invoke-JetsonSudo([string]$addr, [string]$cmd) {
    $pw = $env:TG_SUDO
    if (-not $pw) { $pw = $script:sudoPw }
    if (-not $pw) {
        Emit "prompt" @{ kind = "password"; text = "Jetson sudo password" }
        $pw = [Console]::In.ReadLine()
        if (-not $pw) { Say "  No sudo password was given. Nothing was changed on the Jetson." "Red"; return $null }
        $script:sudoPw = $pw
    }
    Say "  Jetson ($addr): running as root (sudo) ..." "Yellow"
    $psi = New-Object Diagnostics.ProcessStartInfo
    $psi.FileName = "ssh"
    $psi.Arguments = "-o ConnectTimeout=5 -o LogLevel=ERROR -o StrictHostKeyChecking=accept-new -o HostName=$addr jetson `"sudo -S -p '' $cmd`""
    $psi.UseShellExecute = $false
    $psi.CreateNoWindow = $true
    $psi.RedirectStandardInput = $true
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.StandardOutputEncoding = New-Object Text.UTF8Encoding($false)
    $psi.StandardErrorEncoding = New-Object Text.UTF8Encoding($false)
    $p = [Diagnostics.Process]::Start($psi)
    $errTask = $p.StandardError.ReadToEndAsync()
    $bytes = [Text.Encoding]::UTF8.GetBytes($pw + "`n")
    try { $p.StandardInput.BaseStream.Write($bytes, 0, $bytes.Length); $p.StandardInput.BaseStream.Flush() } catch { }
    try { $p.StandardInput.Close() } catch { }
    while ($null -ne ($line = $p.StandardOutput.ReadLine())) { Say "    $line" }
    $p.WaitForExit()
    $err = "$($errTask.Result)"
    foreach ($l in @($err -split "`r?`n" | Where-Object { $_ -and $_ -notmatch "^\[sudo\]" })) { Say "    $l" "DarkGray" }
    if ($err -match "incorrect password|try again|no password was provided|a password is required") {
        Emit "sudo_failed" @{}
        Say "  The Jetson did not accept the sudo password." "Red"
    }
    return $p.ExitCode
}
# Runs the elevated worker (UAC) that sets this PC's addresses, routes and firewall.
function Set-PcProfile($prof) {
    $dir = Join-Path $env:ProgramData "TrafficGenerator"
    New-Item -ItemType Directory -Force -Path $dir | Out-Null
    $tmp = Join-Path $dir ("net_" + [guid]::NewGuid().ToString("N") + ".json")
    $addrs = @(@{ ip = $mgmtPc; prefix = $mgmtPrefix }, @{ ip = $prof.pc.ip; prefix = [int]$prof.pc.prefix })
    $routes = @(@($prof.pc.routes) | Where-Object { $_ } | ForEach-Object { @{ to = $_.to; via = $_.via } })
    $req = @{ ifIndex = $adapter.ifIndex; addresses = $addrs; routes = $routes; port = $Port; videoPort = $VideoPort; probePort = $ProbePort }
    ConvertTo-Json $req -Depth 4 | Set-Content -Path $tmp -Encoding UTF8
    Write-Log ("PC request for the administrator step: " + (ConvertTo-Json $req -Depth 4 -Compress))
    Say "  PC: confirm the administrator prompt (UAC)." "Yellow"
    Emit "uac" @{}
    try {
        Start-Process powershell -Verb RunAs -WindowStyle Hidden -Wait -ArgumentList @(
            "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "`"$PSCommandPath`"", "-WorkerRequest", "`"$tmp`"") -ErrorAction Stop
    } catch {
        Remove-Item $tmp -ErrorAction SilentlyContinue
        Say "  Administrator rights were not given. This PC was not changed." "Red"
        return $false
    }
    $resFile = "$tmp.result"
    if (-not (Test-Path $resFile)) { Say "  The administrator step did not report back." "Red"; return $false }
    $r = Get-Content $resFile -Raw | ConvertFrom-Json
    Remove-Item $tmp, $resFile -ErrorAction SilentlyContinue
    foreach ($l in @($r.log)) { if ($l) { Say "    $l" $(if ($l -like "WARN*") { "Yellow" } else { "Gray" }) } }
    if (-not $r.ok) { Say "  Failed: $($r.error)" "Red"; return $false }
    Say "  PC: OK" "Green"
    return $true
}

function Get-PcState {
    $addrs = @(Get-NetIPAddress -InterfaceIndex $adapter.ifIndex -AddressFamily IPv4 -ErrorAction SilentlyContinue |
               ForEach-Object { "$($_.IPAddress)/$($_.PrefixLength)" })
    $routes = @(Get-NetRoute -InterfaceIndex $adapter.ifIndex -AddressFamily IPv4 -ErrorAction SilentlyContinue |
                Where-Object { $_.NextHop -ne "0.0.0.0" } | ForEach-Object { "$($_.DestinationPrefix),$($_.NextHop)" })
    return @{ addr = $addrs; route = @($routes | Sort-Object -Unique) }
}
# Wanted addresses/routes of one side ("pc" or "jetson") for a profile, as "ip/prefix" and "to,via" strings.
function Get-Wanted($prof, [string]$side) {
    $mgmt = if ($side -eq "pc") { $mgmtPc } else { $mgmtJetson }
    return @{ addr = @("$mgmt/$mgmtPrefix", "$($prof.$side.ip)/$($prof.$side.prefix)")
              route = @(@($prof.$side.routes) | Where-Object { $_ } | ForEach-Object { "$($_.to),$($_.via)" }) }
}
function Test-SameSet($a, $b) {
    return ((@($a | Sort-Object) -join " ") -eq (@($b | Sort-Object) -join " "))
}
# Name of the profile the state matches exactly, or "none".
function Find-Profile($state, [string]$side) {
    foreach ($n in $profileNames) {
        $w = Get-Wanted $profiles.$n $side
        if ((Test-SameSet $state.addr $w.addr) -and (Test-SameSet $state.route $w.route)) { return $n }
    }
    return "none"
}
function Show-Diff([string]$label, $state, $wanted) {
    $add = @($wanted.addr | Where-Object { $state.addr -notcontains $_ })
    $del = @($state.addr | Where-Object { $wanted.addr -notcontains $_ })
    $addR = @($wanted.route | Where-Object { $state.route -notcontains $_ })
    $delR = @($state.route | Where-Object { $wanted.route -notcontains $_ })
    Emit "diff" @{ side = $label; add = $add; del = $del; addRoute = $addR; delRoute = $delR }
    if (($add.Count + $del.Count + $addR.Count + $delR.Count) -eq 0) { Say ("  {0,-7} no change" -f $label); return }
    foreach ($x in $del)  { Say ("  {0,-7} remove address {1}   (leftover)" -f $label, $x) "Yellow" }
    foreach ($x in $delR) { Say ("  {0,-7} remove route   {1}   (leftover)" -f $label, ($x -replace ",", " via ")) "Yellow" }
    foreach ($x in $add)  { Say ("  {0,-7} add address    {1}" -f $label, $x) }
    foreach ($x in $addR) { Say ("  {0,-7} add route      {1}" -f $label, ($x -replace ",", " via ")) }
}
function Format-Items([string[]]$items, [string]$none = "none") {
    $x = @($items | Where-Object { $_ })
    if ($x.Count -eq 0) { return $none }
    return (($x | ForEach-Object { $_ -replace ",", " via " }) -join ", ")
}

# ---------------------------------------------------------------- editing a profile's values
function Test-IPv4([string]$s) {
    $x = $null
    return (($s -match '^\d{1,3}(\.\d{1,3}){3}$') -and [Net.IPAddress]::TryParse($s, [ref]$x))
}
function Get-MaskBits([int]$p) { return [uint32]([Math]::Pow(2, 32) - [Math]::Pow(2, 32 - $p)) }
function ConvertTo-IPString([uint32]$v) {
    $b = [BitConverter]::GetBytes($v)
    [Array]::Reverse($b)
    return (New-Object Net.IPAddress -ArgumentList (, [byte[]]$b)).ToString()
}
function Format-Mask([int]$p) { return ConvertTo-IPString (Get-MaskBits $p) }
# "24", "/24" or "255.255.255.0" -> 24 ($null when not a valid mask)
function ConvertTo-Prefix([string]$s) {
    $s = $s.Trim().TrimStart("/")
    $n = 0
    if ([int]::TryParse($s, [ref]$n)) { if ($n -ge 1 -and $n -le 30) { return $n }; return $null }
    if (-not (Test-IPv4 $s)) { return $null }
    $bits = [Convert]::ToString([int64](ConvertTo-UInt32 $s), 2).PadLeft(32, "0")
    if ($bits -notmatch '^1+0+$') { return $null }
    $p = $bits.IndexOf("0")
    if ($p -gt 30) { return $null }
    return $p
}
# 172.25.1.10, 24 -> 172.25.1.0/24
function Get-Network([string]$ip, [int]$p) {
    return "{0}/{1}" -f (ConvertTo-IPString ((ConvertTo-UInt32 $ip) -band (Get-MaskBits $p))), $p
}
function Get-Gateway($side) { return (@(@($side.routes) | Where-Object { $_ }) | Select-Object -First 1) }
# The ADT's address on the radio link (RF profile, optional): the GDT sends to it, and the ADT passes
# everything on to the Jetson. So this PC reaches the Jetson there (route via the GDT, see Edit-Profile).
function Get-AdtRadioIp($prof) { if ($prof.PSObject.Properties["adt_radio_ip"]) { return "$($prof.adt_radio_ip)" }; return "" }

function Show-Values($prof) {
    $pcGw = Get-Gateway $prof.pc
    $jsGw = Get-Gateway $prof.jetson
    Say ("    PC IP / mask       {0}/{1}  ({2})" -f $prof.pc.ip, $prof.pc.prefix, (Format-Mask $prof.pc.prefix))
    if ($pcGw) {
        $what = if ($pcGw.to -eq "0.0.0.0/0") { "default gateway" } else { "route to $($pcGw.to)" }
        Say ("    PC gateway (GDT)   {0}   ({1})" -f $pcGw.via, $what)
    }
    Say ("    Jetson IP / mask   {0}/{1}  ({2})" -f $prof.jetson.ip, $prof.jetson.prefix, (Format-Mask $prof.jetson.prefix))
    if ($jsGw) { Say ("    Jetson gateway (ADT) {0} (route to {1})" -f $jsGw.via, $jsGw.to) }
    $radio = Get-AdtRadioIp $prof
    if ($radio) { Say ("    Jetson from the PC {0}   (the ADT's radio address; route via the GDT)" -f $radio) }
}

# Asks for one value; Enter keeps the current one. $valid gets the value and returns $true when it is OK.
function Read-Value([string]$label, [string]$current, [scriptblock]$valid, [string]$err) {
    while ($true) {
        $in = "$(Read-Answer ("    {0} [{1}]" -f $label, $current))".Trim()
        if (-not $in) { $in = $current }
        if (& $valid $in) { return $in }
        Say "      $err" "Yellow"
    }
}

# Asks for every value of a profile. The routes are not asked: the PC's gateway (GDT) is its default
# gateway (0.0.0.0/0), the Jetson's route leads to the PC's subnet through the ADT. The default gateway
# keeps the Windows metric (256): the internet stays on Wi-Fi, whose metric is lower.
function Edit-Profile($prof) {
    $routed = [bool](Get-Gateway $prof.pc)
    $ipErr = "Not a valid IPv4 address."
    $maskErr = "Not a valid mask (for example 24 or 255.255.255.0)."
    Say "    Type a new value, or just Enter to keep the one in [ ]." "DarkGray"
    while ($true) {
        $pcIp = Read-Value "PC IP" $prof.pc.ip { param($v) Test-IPv4 $v } $ipErr
        $pcP = ConvertTo-Prefix (Read-Value "PC mask" "$($prof.pc.prefix)" { param($v) $null -ne (ConvertTo-Prefix $v) } $maskErr)
        if ($routed) {
            $pcGw = Read-Value "PC gateway (GDT) IP" (Get-Gateway $prof.pc).via `
                { param($v) (Test-IPv4 $v) -and $v -ne $pcIp -and (Test-Overlap "$v/32" "$pcIp/$pcP") } `
                "Must be an IPv4 address in the PC's subnet ($(Get-Network $pcIp $pcP)), other than the PC's IP."
        }
        $jsIp = Read-Value "Jetson IP" $prof.jetson.ip { param($v) Test-IPv4 $v } $ipErr
        $jsP = ConvertTo-Prefix (Read-Value "Jetson mask" "$($prof.jetson.prefix)" { param($v) $null -ne (ConvertTo-Prefix $v) } $maskErr)
        if ($routed) {
            $jsGw = Read-Value "Jetson gateway (ADT) IP" (Get-Gateway $prof.jetson).via `
                { param($v) (Test-IPv4 $v) -and $v -ne $jsIp -and (Test-Overlap "$v/32" "$jsIp/$jsP") } `
                "Must be an IPv4 address in the Jetson's subnet ($(Get-Network $jsIp $jsP)), other than the Jetson's IP."
            $radio = Read-Value "Jetson address from the PC (ADT radio), - for none" (Get-AdtRadioIp $prof) `
                { param($v) $v -eq "" -or $v -eq "-" -or ((Test-IPv4 $v) -and $v -ne $pcIp -and $v -ne $jsIp) } `
                "Must be an IPv4 address other than the PC's and the Jetson's IP, or - for none."
            if ($radio -eq "-") { $radio = "" }
        }

        $sameNet = Test-Overlap "$pcIp/$pcP" "$jsIp/$jsP"
        $problem = $null
        if ($pcIp -eq $jsIp) { $problem = "The PC and the Jetson cannot have the same IP." }
        elseif ($routed -and $sameNet) { $problem = "Through the modems the PC and the Jetson must be in different subnets." }
        elseif (-not $routed -and (-not $sameNet -or $pcP -ne $jsP)) { $problem = "On the direct cable both sides must be in the same subnet, with the same mask." }
        elseif ((Test-Overlap "$pcIp/$pcP" "$mgmtPc/$mgmtPrefix") -or (Test-Overlap "$jsIp/$jsP" "$mgmtPc/$mgmtPrefix")) {
            $problem = "This overlaps the management subnet $(Get-Network $mgmtPc $mgmtPrefix)."
        }
        if (-not $problem) { break }
        Say "      $problem Enter the values again." "Yellow"
    }
    $prof.pc.ip = $pcIp; $prof.pc.prefix = [int]$pcP
    $prof.jetson.ip = $jsIp; $prof.jetson.prefix = [int]$jsP
    if ($routed) {
        $prof.pc.routes = @([pscustomobject]@{ to = "0.0.0.0/0"; via = $pcGw })
        # The Jetson as this PC reaches it: a route of its own, so that Wi-Fi's default gateway cannot take it.
        if ($radio) { $prof.pc.routes += [pscustomobject]@{ to = "$radio/32"; via = $pcGw } }
        $prof.jetson.routes = @([pscustomobject]@{ to = (Get-Network $pcIp $pcP); via = $jsGw })
        if ($radio) { $prof | Add-Member -NotePropertyName adt_radio_ip -NotePropertyValue $radio -Force }
        elseif ($prof.PSObject.Properties["adt_radio_ip"]) { $prof.PSObject.Properties.Remove("adt_radio_ip") }
    }
    $prof.confirmed = $true
    if ($prof.PSObject.Properties["note"]) { $prof.PSObject.Properties.Remove("note") }
}

# JSON with 2-space indentation (ConvertTo-Json of PowerShell 5.1 is hard to read and edit by hand).
function ConvertTo-PrettyJson($o, [string]$ind = "") {
    $in2 = $ind + "  "
    if ($null -eq $o) { return "null" }
    if ($o -is [bool]) { return $(if ($o) { "true" } else { "false" }) }
    if ($o -is [string]) { return '"' + ($o -replace '\\', '\\' -replace '"', '\"') + '"' }
    if ($o -is [ValueType]) { return "$o" }
    if ($o -is [System.Collections.IEnumerable]) {
        $items = @($o | ForEach-Object { $in2 + (ConvertTo-PrettyJson $_ $in2) })
        if ($items.Count -eq 0) { return "[]" }
        return "[`n" + ($items -join ",`n") + "`n$ind]"
    }
    $props = @($o.PSObject.Properties | ForEach-Object { $in2 + '"' + $_.Name + '": ' + (ConvertTo-PrettyJson $_.Value $in2) })
    return "{`n" + ($props -join ",`n") + "`n$ind}"
}

# Writes one profile back to network_profiles.json (the other profiles are kept as they are in the file).
function Save-Profile([string]$name, $prof) {
    $fresh = Get-Content $profilesFile -Raw | ConvertFrom-Json
    $fresh.profiles.$name = $prof
    [IO.File]::WriteAllText($profilesFile, (ConvertTo-PrettyJson $fresh) + "`n", (New-Object Text.UTF8Encoding($false)))
}

# ====================================================================== load profiles
try { $host.UI.RawUI.WindowTitle = "Network setup PC <-> Jetson" } catch { }
Say ""
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$script:logFile = Join-Path $logDir ("setup_network_{0:yyyy-MM-dd_HHmmss}.log" -f (Get-Date))
Get-ChildItem $logDir -Filter "setup_network_*.log" | Sort-Object Name -Descending | Select-Object -Skip 50 | Remove-Item -ErrorAction SilentlyContinue
$repoVersion = "$(Get-Content (Join-Path (Split-Path (Split-Path $here -Parent) -Parent) 'VERSION') -TotalCount 1 -ErrorAction SilentlyContinue)".Trim()
Write-Log ("setup_network {0} on {1} by {2}. Arguments: {3}" -f $repoVersion, $env:COMPUTERNAME, $env:USERNAME, $(if ($PSBoundParameters.Count) { ($PSBoundParameters.GetEnumerator() | ForEach-Object { "-$($_.Key) $($_.Value)" }) -join " " } else { "none" }))
trap { Write-Log ("ERROR: " + $_.Exception.Message + " (line " + $_.InvocationInfo.ScriptLineNumber + ")") }
Say "=== Network setup: PC <-> Jetson ===" "Cyan"

if (-not (Test-Path $profilesFile)) { Fail "Missing $profilesFile" }
try { $cfg = Get-Content $profilesFile -Raw | ConvertFrom-Json } catch { Fail "network_profiles.json is not valid JSON: $($_.Exception.Message)" }
$profiles = $cfg.profiles
$profileNames = @($profiles.PSObject.Properties.Name)
$mgmtPc = $cfg.management.pc
$mgmtJetson = $cfg.management.jetson
$mgmtPrefix = [int]$cfg.management.prefix
if ($IP) { $profiles.lan.pc.ip = $IP }
if ($Prefix -gt 0) { $profiles.lan.pc.prefix = $Prefix; $profiles.lan.jetson.prefix = $Prefix }
if ($JetsonIP) { $profiles.lan.jetson.ip = $JetsonIP }

$last = $null
if (Test-Path $lastRunFile) {
    try { $last = Get-Content $lastRunFile -Raw | ConvertFrom-Json } catch { $last = $null }
    if ($last -and $profileNames -notcontains $last.profile) { $last = $null }
}

# ====================================================================== 1. connect
Step "[1/5] Connect to the Jetson over the direct cable"
$via = $null
$pingOnly = $null
foreach ($c in @($mgmtJetson, $profiles.lan.jetson.ip) | Select-Object -Unique) {
    if (-not (Test-Ping $c 2 700)) { continue }
    if (-not $pingOnly) { $pingOnly = $c }
    $r = Invoke-Jetson $c "echo ok"
    if ($r -contains "ok") { $via = $c; break }
}

if (-not $via) {
    if ($pingOnly) {
        Say "  The Jetson answers ping at $pingOnly, but SSH does not work." "Yellow"
        Say "  Run video_stream\windows\setup_ssh.bat once, then run this again." "Yellow"
    } else {
        Say "  The Jetson does not answer (tried $mgmtJetson and $($profiles.lan.jetson.ip))." "Yellow"
        Say "  Check the cable. If this is the first setup, this PC must be set up first." "Yellow"
    }
    Say ""
    if (-not (Read-YesNo "Set up only this PC for the LAN profile (like before), and the Jetson by hand?")) { Fail "Cancelled. Nothing was changed." }

    $wired = @(Get-NetAdapter -Physical -ErrorAction SilentlyContinue | Where-Object {
        $_.Status -eq "Up" -and $_.InterfaceDescription -notmatch "Wi-?Fi|Wireless|WLAN|Bluetooth" })
    if ($wired.Count -eq 0) { Fail "No connected wired adapter was found. Plug in the cable to the Jetson (and power it on), then run this again." }
    for ($i = 0; $i -lt $wired.Count; $i++) {
        $a = $wired[$i]
        $cur = (Get-NetIPAddress -InterfaceIndex $a.ifIndex -AddressFamily IPv4 -ErrorAction SilentlyContinue | Select-Object -ExpandProperty IPAddress) -join ", "
        Say ("  [{0}] {1,-18} {2}  ({3}, now: {4})" -f ($i + 1), $a.Name, $a.InterfaceDescription, $a.LinkSpeed, $cur)
    }
    $n = 0
    $opts = @(for ($i = 0; $i -lt $wired.Count; $i++) { "$($wired[$i].Name) - $($wired[$i].InterfaceDescription)" })
    if (-not [int]::TryParse((Read-Answer "Which adapter is the cable to the Jetson? Enter its number" "choice" @{ options = $opts }), [ref]$n) -or $n -lt 1 -or $n -gt $wired.Count) {
        Fail "Invalid choice. Nothing was changed."
    }
    $adapter = $wired[$n - 1]
    if (-not (Set-PcProfile $profiles.lan)) { Finish 1 }
    Say ""
    Say "Next, on the Jetson:  ./setup_network.sh      (then ping $($profiles.lan.jetson.ip) from this PC)" "Cyan"
    Say "Then run video_stream\windows\setup_ssh.bat once, and this script again." "Cyan"
    Finish 0
}

$routeTo = Find-NetRoute -RemoteIPAddress $via -ErrorAction SilentlyContinue | Where-Object { $_.InterfaceIndex } | Select-Object -First 1
$adapter = $null
if ($routeTo) { $adapter = Get-NetAdapter -InterfaceIndex $routeTo.InterfaceIndex -ErrorAction SilentlyContinue }
if (-not $adapter) { Fail "  Could not find the adapter that leads to $via." }
$viaText = if ($via -eq $mgmtJetson) { "management address" } else { "LAN address - the management address is added in this run" }
Say "  Jetson found at $via ($viaText)" "Green"
Say "  PC adapter: $($adapter.Name)  ($($adapter.InterfaceDescription), $($adapter.LinkSpeed))"
Emit "connected" @{ via = $via; management = ($via -eq $mgmtJetson); adapter = $adapter.Name; adapterDesc = $adapter.InterfaceDescription; speed = "$($adapter.LinkSpeed)" }
if (-not (Copy-JetsonScript $via)) { Fail "  Could not copy setup_network.sh to the Jetson." }

# ====================================================================== 2. exchange
Step "[2/5] Exchange information"
$pc = Get-PcState
$js = Read-JetsonInfo $via
if (-not $js.iface) { Fail "  Could not read the Jetson's network state." }
$jsState = @{ addr = @($js.addr); route = @($js.route | Sort-Object -Unique) }

Say "  PC      $($adapter.Name): $(Format-Items $pc.addr)"
Say "          routes: $(Format-Items $pc.route)   matches profile: $(Find-Profile $pc 'pc')"
Say "  Jetson  $($js.iface) ($($js.link), $($js.speed) Mb/s): $(Format-Items $jsState.addr)"
Say "          routes: $(Format-Items $jsState.route)   matches profile: $(Find-Profile $jsState 'jetson')"
$ver = @()
if ($js.version_iperf_web) { $ver += "iperf_web $($js.version_iperf_web)" }
if ($js.version_video_stream) { $ver += "video_stream $($js.version_video_stream)" }
if ($ver) { Say "          installed: $($ver -join ', ')" }
$jsClock = [DateTimeOffset]::FromUnixTimeSeconds([long]$js.clock).UtcDateTime
$skew = [Math]::Abs(([DateTime]::UtcNow - $jsClock).TotalSeconds)
$clockNote = if ($skew -gt 60) { "  (wrong - set from this PC in step 4)" } else { "" }
Say ("          clock: {0:yyyy-MM-dd HH:mm} UTC{1}" -f $jsClock, $clockNote) $(if ($skew -gt 60) { "Yellow" } else { "Gray" })
if ($js.state_profile) { Say "          last applied on the Jetson: $($js.state_profile)" }
foreach ($o in @($js.other)) { if ($o) { Say "          other interface: $($o -replace ',', ' ')" "DarkGray" } }
if ($js.probe_started) {
    # What the Jetson saw during the last RF run (rf_probe.py), also when its reports did not reach this PC.
    $pStart = [DateTimeOffset]::FromUnixTimeSeconds([long]$js.probe_started).LocalDateTime
    $pState = if ($js.probe_alive) { "still running" } else { "ended: $($js.probe_ended)" }
    Say ("  Last RF probe on the Jetson: started {0:yyyy-MM-dd HH:mm}, {1}. Since the cable moved ({2} s):" -f $pStart, $pState, $js.probe_seconds)
    Say ("          ADT answered {0}/{1}, PC answered {2}/{3}, reports sent to this PC: {4}" -f `
        $js.probe_gw_answered, $js.probe_gw_tries, $js.probe_pc_answered, $js.probe_pc_tries, $js.probe_reports_sent)
    if ($js.probe_udp_listen) {
        $from = if ($js.probe_pc_udp_from) { " (from $($js.probe_pc_udp_from))" } else { "" }
        Say ("          this PC's UDP datagrams that reached the Jetson: {0}{1}, answered {2}" -f [int]$js.probe_pc_udp_in, $from, [int]$js.probe_pc_udp_echoed)
    }
    if ("$($js.probe_echo_watch)" -eq "1") {
        if ($js.probe_echo_from) { Say "          pings from other computers: $($js.probe_echo_from)" "DarkGray" }
    }
}
Emit "state" @{
    pc = @{ adapter = $adapter.Name; addr = @($pc.addr); route = @($pc.route); profile = (Find-Profile $pc 'pc') }
    jetson = @{ iface = "$($js.iface)"; link = "$($js.link)"; speed = "$($js.speed)"; addr = @($jsState.addr); route = @($jsState.route)
                profile = (Find-Profile $jsState 'jetson'); iperfWeb = "$($js.version_iperf_web)"; videoStream = "$($js.version_video_stream)"
                clockSkew = [int]$skew; lastApplied = "$($js.state_profile)"; other = @($js.other | Where-Object { $_ }) }
    last = $(if ($last) { @{ profile = $last.profile; time = $last.time; verify = $last.verify } } else { $null })
}
if ($last) {
    Say ("  Last run: {0}, {1}, verify {2}" -f $last.profile.ToUpper(), $last.time, $last.verify)
} else {
    Say "  Last run: none"
}

# ====================================================================== 3. decide
Step "[3/5] Decide"
$choice = $Profile
if (-not $choice) {
    for ($i = 0; $i -lt $profileNames.Count; $i++) {
        $p = $profiles.($profileNames[$i])
        $extra = if ($p.confirmed -eq $false) { "   (values not confirmed yet)" } else { "" }
        Say ("  [{0}] {1,-4} {2}{3}" -f ($i + 1), $profileNames[$i].ToUpper(), $p.description, $extra)
    }
    if ($last) { Say ("  [Enter] Same as last run ({0})" -f $last.profile.ToUpper()) }
    while (-not $choice) {
        $ans = Read-Answer "Choose"
        $n = 0
        if (-not $ans -and $last) { $choice = "last" }
        elseif ([int]::TryParse($ans, [ref]$n) -and $n -ge 1 -and $n -le $profileNames.Count) { $choice = $profileNames[$n - 1] }
        elseif ($ans -and $profileNames -contains $ans.ToLower()) { $choice = $ans.ToLower() }
        else { Say "  Enter a number from the list." "Yellow" }
    }
}
if ($choice -eq "last") {
    if (-not $last) { Fail "  There is no last run yet. Choose lan or rf." }
    $choice = $last.profile
}
$prof = $profiles.$choice
Say "  Profile: $($choice.ToUpper()) - $($prof.description)" "Green"
Emit "decided" @{ profile = $choice; description = "$($prof.description)"; moveCables = [bool]$prof.move_cables }
Show-Values $prof
if (-not $Profile -and -not $DryRun) {
    # Interactive: the values can be edited here, and are saved in network_profiles.json.
    while ($true) {
        $hint = if ($prof.confirmed -eq $false) { "use these values (not confirmed yet)" } else { "continue" }
        $ans = Read-Answer "  [E] Edit the values (IPs, masks, GDT, ADT, Jetson address from the PC), [Enter] $hint"
        if ($ans -notmatch "^[Ee]") { break }
        Edit-Profile $prof
        Save-Profile $choice $prof
        Say "  Saved in network_profiles.json." "Green"
        Show-Values $prof
    }
} elseif ($prof.confirmed -eq $false) {
    Say "  Note: $($prof.note)" "Yellow"
}

$wantPc = Get-Wanted $prof "pc"
$wantJs = Get-Wanted $prof "jetson"
# Another interface on one of the wanted subnets would take the traffic.
$clash = @()
foreach ($o in @(Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue | Where-Object { $_.InterfaceIndex -ne $adapter.ifIndex -and $_.IPAddress -notlike "127.*" })) {
    foreach ($w in $wantPc.addr) {
        if (Test-Overlap "$($o.IPAddress)/$($o.PrefixLength)" $w) { $clash += "PC '$($o.InterfaceAlias)' has $($o.IPAddress)/$($o.PrefixLength) (same subnet as $w)" }
    }
}
foreach ($o in @($js.other)) {
    if (-not $o) { continue }
    $oIf, $oAddr = $o -split ","
    foreach ($w in $wantJs.addr) { if (Test-Overlap $oAddr $w) { $clash += "Jetson '$oIf' has $oAddr (same subnet as $w)" } }
}
if ($clash) {
    $clash | ForEach-Object { Say "  Warning: $_" "Yellow" }
    if (-not (Read-YesNo "  The tests may go through the wrong interface. Continue anyway?")) { Fail "Cancelled. Nothing was changed." }
}

Say ""
Say "  Changes:"
Show-Diff "PC" $pc $wantPc
Show-Diff "Jetson" $jsState $wantJs
if ($DryRun) { Say ""; Say "Dry run: nothing was changed." "Cyan"; Emit "dryrun" @{}; Finish 0 }

# ====================================================================== 4. apply
Step "[4/5] Apply"
if ($via -ne $mgmtJetson -and $choice -ne "lan") {
    # First run: the Jetson has no management address yet. Add it with the LAN profile (keeps
    # the current address, so this SSH session survives), then switch to the chosen profile.
    Say "  First run: adding the management address on the Jetson first."
    if (-not (Set-JetsonProfile $via "lan" $profiles.lan)) { Fail "  The Jetson part failed (see above). This PC was not changed." }
    if (-not (Set-PcProfile $prof)) { Fail "  This PC was not set. Run again." }
    $ok = $false
    for ($i = 0; $i -lt 10 -and -not $ok; $i++) { $ok = Test-Ping $mgmtJetson 1 1000 }
    if (-not $ok) { Fail "  The Jetson's management address $mgmtJetson does not answer." }
    if (-not (Set-JetsonProfile $mgmtJetson $choice $prof)) { Fail "  The Jetson part failed (see above). Run again." }
} else {
    if (-not (Set-JetsonProfile $via $choice $prof)) { Fail "  The Jetson part failed (see above). This PC was not changed." }
    if (-not (Set-PcProfile $prof)) { Fail "  This PC was not set. Run again." }
}

$pcAfter = Get-PcState
$ok = $false
for ($i = 0; $i -lt 10 -and -not $ok; $i++) { $ok = Test-Ping $mgmtJetson 1 1000 }
$jsAfter = if ($ok) { Read-JetsonInfo $mgmtJetson } else { @{ addr = @(); route = @() } }
$jsAfterState = @{ addr = @($jsAfter.addr); route = @($jsAfter.route | Sort-Object -Unique) }
$pcOk = (Test-SameSet $pcAfter.addr $wantPc.addr) -and (Test-SameSet $pcAfter.route $wantPc.route)
$jsOk = (Test-SameSet $jsAfterState.addr $wantJs.addr) -and (Test-SameSet $jsAfterState.route $wantJs.route)
$pcRoutes = if ($pcAfter.route) { "; routes " + (Format-Items $pcAfter.route) } else { "" }
$jsRoutes = if ($jsAfterState.route) { "; routes " + (Format-Items $jsAfterState.route) } else { "" }
Say ("  PC      now: {0}{1}" -f (Format-Items $pcAfter.addr), $pcRoutes) $(if ($pcOk) { "Green" } else { "Red" })
Say ("  Jetson  now: {0}{1}" -f (Format-Items $jsAfterState.addr "unknown"), $jsRoutes) $(if ($jsOk) { "Green" } else { "Red" })
Emit "applied" @{ pc = @($pcAfter.addr); pcRoutes = @($pcAfter.route); jetson = @($jsAfterState.addr); jetsonRoutes = @($jsAfterState.route); pcOk = $pcOk; jetsonOk = $jsOk }
if (-not ($pcOk -and $jsOk)) { Fail "  The result does not match the profile. Run again." }

if ($prof.move_cables) {
    Say ""
    Say "  Now move the cables:" "Cyan"
    Say "    PC adapter '$($adapter.Name)'  ->  the ground modem"
    Say "    Jetson $($js.iface)  ->  the air modem"
    Read-Answer "  Press Enter when the cables are connected" "cables" @{ pcAdapter = $adapter.Name; jetsonIface = "$($js.iface)" } | Out-Null
}

# ====================================================================== 5. verify
Step "[5/5] Verify"
$checks = @()
function Add-Check([string]$name, [string]$result, [string]$detail) {
    $script:checks += [pscustomobject]@{ name = $name; result = $result; detail = $detail }
    Emit "check" @{ name = $name; result = $result; detail = $detail }
    $color = switch ($result) { "PASS" { "Green" } "FAIL" { "Red" } "WARN" { "Yellow" } default { "Gray" } }
    Say ("  {0,-4}  {1,-18} {2}" -f $result, $name, $detail) $color
}
# A second line under the last check (shown, and kept in last_run.json).
function Add-Note([string]$text, [string]$color = "Gray") {
    $c = $script:checks[-1]
    $c.detail = "$($c.detail); $text"
    Emit "note" @{ name = $c.name; text = $text; c = $color }
    Say ("  {0,-4}  {1,-18} {2}" -f "", "", $text) $color
}
# The newest report of the Jetson's RF probe (rf_probe.py) that arrived by $until, or $null.
# Answers of the probe to this PC's UDP datagrams ("setup_network! echo ...") are counted in $script:udpEchoes.
$script:udpEchoes = 0
function Read-ProbeReport($udp, [datetime]$until) {
    if (-not $udp) { return $null }
    $last = $null
    while ($true) {
        if ($udp.Available -eq 0) {
            $left = [int]($until - (Get-Date)).TotalMilliseconds
            if ($last -or $left -le 0) { break }
            $udp.Client.ReceiveTimeout = [Math]::Min($left, 1000)
        }
        $ep = New-Object Net.IPEndPoint([Net.IPAddress]::Any, 0)
        try { $bytes = $udp.Receive([ref]$ep) } catch { continue }
        if ([Text.Encoding]::ASCII.GetString($bytes, 0, [Math]::Min($bytes.Length, 19)) -eq "setup_network! echo") {
            $script:udpEchoes++
            continue
        }
        try {
            $r = [Text.Encoding]::UTF8.GetString($bytes) | ConvertFrom-Json
            if ($r.version) { $r | Add-Member -NotePropertyName from -NotePropertyValue $ep.Address.ToString() -Force; $last = $r }
        } catch { }
    }
    if ($last) { Write-Log ("Jetson report: " + (ConvertTo-Json $last -Compress)) } else { Write-Log "Jetson report: none" }
    return $last
}
$target = $prof.jetson.ip
$timeout = if ($prof.move_cables) { 3000 } else { 1000 }

if (-not $prof.move_cables) {
    Add-Check "Management link" $(if (Test-Ping $mgmtJetson 2 1000) { "PASS" } else { "FAIL" }) "$mgmtPc -> $mgmtJetson"
}

if ($prof.move_cables) {
    # Through the modems: PC -> GDT, Jetson -> ADT, PC -> Jetson, Jetson -> PC. There is no management link
    # while the cables are on the modems, so the Jetson's part comes from its RF probe (rf_probe.py): it
    # reports to this PC over UDP, and it counts and answers the UDP datagrams of the PC -> Jetson check.
    # This PC reaches the Jetson at the ADT's radio address (the ADT passes everything on to the Jetson).
    $udp = $null
    try { $udp = New-Object Net.Sockets.UdpClient($ProbePort) }
    catch { Say "  Note: UDP port $ProbePort is in use here - the Jetson's reports cannot be received." "Yellow" }
    $listenFrom = Get-Date
    $pcGw = Get-Gateway $prof.pc
    $gdtOk = $pcGw -and (Test-Ping $pcGw.via 2 $timeout)

    $radio = Get-AdtRadioIp $prof
    $pcTarget = if ($radio) { $radio } else { $prof.jetson.ip }
    $udpSent = 0
    if ($udp) {
        for ($i = 1; $i -le 10; $i++) {
            $b = [Text.Encoding]::ASCII.GetBytes("setup_network! udp $i")
            try { [void]$udp.Send($b, $b.Length, $pcTarget, $ProbePort); $udpSent++ } catch { }
            Start-Sleep -Milliseconds 200
        }
    }
    # The Jetson reports once a second: wait a little, so that the report counts the datagrams above.
    Start-Sleep -Milliseconds 1500
    $until = (Get-Date).AddSeconds(3)
    if ($listenFrom.AddSeconds(15) -gt $until) { $until = $listenFrom.AddSeconds(15) }
    $probe = Read-ProbeReport $udp $until
    if ($udp) { $udp.Close() }
    $udpIn = if ($probe) { [int]$probe.pc_udp_in } else { 0 }
    $reached = ($udpIn -gt 0) -or ($script:udpEchoes -gt 0)

    if ($pcGw) {
        Add-Check "PC -> GDT" $(if ($gdtOk) { "PASS" } else { "WARN" }) ("$($prof.pc.ip) -> $($pcGw.via)" + $(if (-not $gdtOk) { "  no answer (a modem may ignore ping)" } else { "" }))
    }
    if ($probe) {
        $adtOk = "$($probe.gw_ok)" -eq "1"
        Add-Check "Jetson -> ADT" $(if ($adtOk) { "PASS" } else { "WARN" }) ("$($probe.jetson) -> $($probe.gw)  (reported by the Jetson" + $(if ($adtOk) { ")" } else { ": no answer; a modem may ignore ping)" }))
    } else {
        Add-Check "Jetson -> ADT" "?" "unknown - no report from the Jetson"
    }

    Add-Check "PC -> Jetson" $(if ($reached) { "PASS" } else { "FAIL" }) "$($prof.pc.ip) -> $pcTarget  UDP $ProbePort"
    $back = "$($script:udpEchoes)/$udpSent answers came back"
    if (-not $udp) {
        Add-Note "not tested: UDP port $ProbePort is in use on this PC" "Yellow"
    } elseif ($probe -and "$($probe.udp_listen)" -ne "1") {
        Add-Note "the Jetson could not listen on UDP $ProbePort; $back" "Yellow"
    } elseif ($probe) {
        $src = @("$($probe.pc_udp_from)" -split " " | Where-Object { $_ } | ForEach-Object { ($_ -split ":")[0] }) | Select-Object -First 1
        if ($udpIn -gt 0) {
            Add-Note "the Jetson got $udpIn/$udpSent datagrams (it sees this PC as $src); $back" $(if ($script:udpEchoes -gt 0) { "Gray" } else { "Yellow" })
        } else {
            $others = @("$($probe.echo_from)" -split " " | Where-Object { $_ } | ForEach-Object { $a, $n = $_ -split ":"; "$a x$n" })
            $o = if ($others) { " (it did get pings from other computers: $($others -join ', '))" } else { "" }
            Add-Note "none of the $udpSent datagrams reached the Jetson$o" "Yellow"
        }
    } elseif ($script:udpEchoes -gt 0) {
        Add-Note "$back (no report from the Jetson)"
    } else {
        Add-Note "no answer, and no report from the Jetson" "DarkGray"
    }

    if ($probe) {
        Add-Check "Jetson -> PC" "PASS" "$($probe.jetson) -> $($prof.pc.ip)  (the Jetson's report arrived from $($probe.from))"
    } else {
        Add-Check "Jetson -> PC" "FAIL" "$($prof.jetson.ip) -> $($prof.pc.ip)  no report from the Jetson in 15 s"
        Add-Note "the Jetson's own results are shown in the next run, over the direct cable" "DarkGray"
    }
    if ($reached) {
        # ping does not pass through the modems: only the web page (TCP), as a warning.
        $web = Test-TcpPort $pcTarget 8080 ($timeout * 2)
        Add-Check "iperf_web page" $(if ($web) { "PASS" } else { "WARN" }) $(if ($web) { "http://${pcTarget}:8080" } else { "http://${pcTarget}:8080 not answering" })
    }
} else {
    $reached = $false
    for ($i = 0; $i -lt 10 -and -not $reached; $i++) { $reached = Test-Ping $target 1 $timeout }
    Add-Check "PC -> Jetson" $(if ($reached) { "PASS" } else { "FAIL" }) "$($prof.pc.ip) -> $target"
}

if ($reached -and -not $prof.move_cables) {
    $rtts = @()
    for ($i = 0; $i -lt 5; $i++) { $r = Send-Ping $target 32 $timeout; if ($r -and $r.Status -eq "Success") { $rtts += $r.RoundtripTime } }
    if ($rtts) { Add-Check "Round trip (32 B)" "INFO" ("avg {0:0} ms, max {1} ms" -f ($rtts | Measure-Object -Average).Average, ($rtts | Measure-Object -Maximum).Maximum) }

    $firstVia = @(@($prof.pc.routes) | Where-Object { $_ } | ForEach-Object { $_.via }) | Select-Object -First 1
    $hops = @(Get-Hops $target 8 $timeout)
    $pathOk = ($hops[-1] -eq $target) -and (-not $firstVia -or $hops[0] -eq $firstVia)
    Add-Check "Path" $(if ($pathOk) { "PASS" } else { "FAIL" }) ($hops -join " -> ")

    # Only measured, never set: a link (e.g. the radio) that carries less than 1500 bytes is a warning.
    $mtu = Get-PathMtu $target $timeout
    if ($mtu -ge 1500) { Add-Check "Path MTU" "INFO" "1500 bytes" }
    elseif ($mtu -gt 0) { Add-Check "Path MTU" "WARN" "$mtu bytes - the link carries only $mtu bytes; TCP and the web page may stall" }
    else { Add-Check "Path MTU" "WARN" "even 576-byte packets do not pass; TCP and the web page may stall" }

    $back = Invoke-Jetson $mgmtJetson "ping -c 2 -W 1 $($prof.pc.ip) >/dev/null && echo ok"
    $backOk = $back -contains "ok"
    Add-Check "Jetson -> PC" $(if ($backOk) { "PASS" } else { "FAIL" }) ("$target -> $($prof.pc.ip)" + $(if (-not $backOk) { "  (Windows firewall blocks ping?)" } else { "" }))
    $web = Test-TcpPort $target 8080 ($timeout * 2)
    Add-Check "iperf_web page" $(if ($web) { "PASS" } else { "WARN" }) $(if ($web) { "http://${target}:8080" } else { "not answering - is iperf_web running on the Jetson?" })
}
if ($prof.move_cables) { Add-Check "Management link" "INFO" "not reachable while the cables are on the modems (expected)" }

$verdict = if ($checks | Where-Object { $_.result -eq "FAIL" }) { "FAIL" } else { "PASS" }
$run = [pscustomobject][ordered]@{
    profile = $choice
    time    = (Get-Date).ToString("yyyy-MM-dd HH:mm")
    verify  = $verdict
    adapter = $adapter.Name
    log     = $script:logFile
    pc      = [pscustomobject][ordered]@{ addresses = @($pcAfter.addr); routes = @($pcAfter.route) }
    jetson  = [pscustomobject][ordered]@{ addresses = @($jsAfterState.addr); routes = @($jsAfterState.route) }
    checks  = @($checks)
}
[IO.File]::WriteAllText($lastRunFile, (ConvertTo-PrettyJson $run) + "`n", (New-Object Text.UTF8Encoding($false)))

$pageHost = if ($prof.move_cables) { $pcTarget } else { $target }
Emit "result" @{ verdict = $verdict; profile = $choice; page = "http://${pageHost}:8080"; log = "$script:logFile" }
Say ""
if ($verdict -eq "PASS") {
    Say "Result: PASS ($($choice.ToUpper())). Saved in last_run.json." "Green"
    Say "Next: double-click start_server.bat (opens http://${pageHost}:8080 on the PC and on the Jetson)" "Cyan"
    Finish 0
}
Say "Result: FAIL ($($choice.ToUpper())). Saved in last_run.json." "Red"
if ($prof.move_cables) {
    Say "Check the modems' routes. To go back: connect the direct cable again and run this script." "Yellow"
}
Finish 1
