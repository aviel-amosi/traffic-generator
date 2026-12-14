# Copies the Jetson parts of this repo (iperf_web\jetson, video_stream\jetson) to the Jetson.
# The old files are backed up on the Jetson first, and every copied file is checked (md5).
#
#   deploy_jetson.bat                    -> install the version in this folder
#   deploy_jetson.bat -Status            -> only compare the Jetson with this folder, change nothing
#   deploy_jetson.bat -Rollback          -> put back the previous version (the last backup)
#   deploy_jetson.bat -Restart           -> also restart iperf_web (asks for the Jetson sudo password)
#   deploy_jetson.bat -Tool iperf_web    -> only one tool: iperf_web or video_stream
#   deploy_jetson.bat -Force             -> copy even when the Jetson is already up to date
#
# Needs the passwordless 'jetson' SSH alias (video_stream\windows\setup_ssh.bat creates it). When the
# alias does not answer (the PC is set to RF), the Jetson's management address is used instead.

param(
    [switch]$Status,
    [switch]$Rollback,
    [switch]$Restart,
    [switch]$Force,
    [ValidateSet("all", "iperf_web", "video_stream")] [string]$Tool = "all",
    [string]$Target = "jetson",
    [string]$IperfWebDir = "Desktop/iperf_gui/jetson_web",   # relative to /home/nvidia
    [string]$VideoDir = "video_stream",                      # relative to /home/nvidia
    [string]$Address = "",                                   # reach the Jetson at this address (start_server -UpdateJetson: the radio address in RF)
    [switch]$NoPause
)

$repo = Split-Path $PSScriptRoot -Parent
$sshOpts = @("-o", "BatchMode=yes", "-o", "ConnectTimeout=5", "-o", "LogLevel=ERROR")
$remoteTool = ".deploy_tools/jetson_side.sh"

# TrafficGenerator.exe runs this with TG_GUI=1: the output then also carries "##TG {json}" events, and
# -Restart takes the sudo password from TG_SUDO (sudo -S, no terminal).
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
function Finish([int]$code) {
    Say ""
    Emit "end" @{ code = $code }
    if (-not $NoPause) { Read-Host "Press Enter to close" | Out-Null }
    exit $code
}
function Fail([string]$msg) { Say $msg "Red"; Finish 1 }

# Runs jetson_side.sh on the Jetson and returns its output lines.
function Invoke-Jetson([string[]]$a) {
    $cmd = "bash $remoteTool " + (($a | ForEach-Object { "'" + $_ + "'" }) -join " ")
    $out = & ssh @sshOpts $Target $cmd 2>$null
    if ($LASTEXITCODE -eq 255) { Fail "Lost the SSH connection to the Jetson." }
    $lines = @($out)
    $err = $lines | Where-Object { $_ -like "ERROR*" }
    if ($LASTEXITCODE -ne 0 -or $err) { Fail ("Jetson: " + (($lines | Select-Object -Last 5) -join " | ")) }
    return $lines
}

# Parses MARKER / MD5 / MISSING lines from jetson_side.sh.
function Read-State([string[]]$lines) {
    $s = @{ Marker = @{}; Md5 = @{} }
    foreach ($l in $lines) {
        if ($l -match '^MARKER (\w+)=(.*)$') { $s.Marker[$matches[1]] = $matches[2] }
        elseif ($l -match '^MD5 ([0-9a-f]{32}) (.+)$') { $s.Md5[$matches[2]] = $matches[1] }
    }
    return $s
}

function Get-VersionText($marker) {
    if (-not $marker.ContainsKey("version")) { return "unknown (deployed before this script existed)" }
    $t = "$($marker['version']) (commit $($marker['commit'])"
    if ($marker["changes"] -eq "uncommitted") { $t += ", with uncommitted changes" }
    return "$t)"
}

# Prints a per-file comparison. Returns $true when every local file is identical on the Jetson.
function Show-Compare($t, $state) {
    $same = $true
    foreach ($f in $t.Files) {
        $remote = $state.Md5[$f]
        if (-not $remote) { Say ("    {0,-24} missing on the Jetson" -f $f) "Yellow"; $same = $false }
        elseif ($remote -ne $t.Md5[$f]) { Say ("    {0,-24} different" -f $f) "Yellow"; $same = $false }
        else { Say ("    {0,-24} same" -f $f) "DarkGray" }
    }
    return $same
}

# ---------------------------------------------------------------- local side
$version = (Get-Content (Join-Path $repo "VERSION") -TotalCount 1).Trim()
$commit = (& git -C $repo rev-parse --short HEAD 2>$null)
if (-not $commit) { $commit = "none" }
$dirty = @(& git -C $repo status --porcelain -- iperf_web/jetson video_stream/jetson VERSION 2>$null)
$changes = if ($dirty.Count -gt 0) { "uncommitted" } else { "committed" }

$tools = @(
    [pscustomobject]@{ Name = "iperf_web";    Local = Join-Path $repo "iperf_web\jetson";    Remote = $IperfWebDir },
    [pscustomobject]@{ Name = "video_stream"; Local = Join-Path $repo "video_stream\jetson"; Remote = $VideoDir }
) | Where-Object { $Tool -eq "all" -or $_.Name -eq $Tool }

foreach ($t in $tools) {
    $files = @(Get-ChildItem -Path $t.Local -File | Where-Object { $_.Extension -ne ".pyc" })
    $t | Add-Member Files ([string[]]($files | ForEach-Object { $_.Name }))
    $t | Add-Member Paths ([string[]]($files | ForEach-Object { $_.FullName }))
    $md5 = @{}
    foreach ($f in $files) { $md5[$f.Name] = (Get-FileHash -Algorithm MD5 $f.FullName).Hash.ToLower() }
    $t | Add-Member Md5 $md5
}

try { $host.UI.RawUI.WindowTitle = "Deploy to Jetson ($Target)" } catch { }
Say ""
Say "=== Deploy to the Jetson ===" "Cyan"
$localText = "$version (commit $commit"
if ($changes -eq "uncommitted") { $localText += ", with uncommitted changes" }
Say "  This folder: $localText)"

# ---------------------------------------------------------------- connect
# The alias points to the LAN address. When the PC is set to another profile (RF), the Jetson still
# answers at the management address on the direct cable, like setup_network.bat uses it.
$mgmt = "10.99.0.2"
try { $mgmt = (Get-Content (Join-Path $repo "iperf_web\windows\network_profiles.json") -Raw | ConvertFrom-Json).management.jetson } catch { }
$viaOpts = @()
if ($Address) {
    $viaOpts = @("-o", "HostName=$Address", "-o", "StrictHostKeyChecking=accept-new")
    $sshOpts += $viaOpts
}
& ssh @sshOpts $Target "mkdir -p .deploy_tools" 2>$null
if ($LASTEXITCODE -ne 0 -and $Address) {
    Fail "Cannot reach the Jetson over SSH at $Address."
} elseif ($LASTEXITCODE -ne 0) {
    $viaOpts = @("-o", "HostName=$mgmt", "-o", "StrictHostKeyChecking=accept-new")
    & ssh @sshOpts @viaOpts $Target "mkdir -p .deploy_tools" 2>$null
    if ($LASTEXITCODE -ne 0) {
        Fail "Cannot reach the Jetson over SSH ('$Target', also tried the management address $mgmt). Check the cable and run video_stream\windows\setup_ssh.bat once."
    }
    $sshOpts += $viaOpts
    Say "  Jetson: reached at the management address $mgmt ('$Target' did not answer)"
}
& scp -q @sshOpts (Join-Path $PSScriptRoot "jetson_side.sh") "${Target}:$remoteTool" 2>$null
if ($LASTEXITCODE -ne 0) { Fail "Could not copy jetson_side.sh to the Jetson." }
& ssh @sshOpts $Target "sed -i 's/\r$//' $remoteTool" 2>$null

# ---------------------------------------------------------------- status
$upToDate = @{}
$sameFiles = @{}
foreach ($t in $tools) {
    $state = Read-State (Invoke-Jetson (@("status", $t.Remote) + $t.Files))
    Say ""
    Say "  $($t.Name)  ->  ~/$($t.Remote)" "White"
    Say "    on the Jetson: $(Get-VersionText $state.Marker)"
    $same = Show-Compare $t $state
    $sameFiles[$t.Name] = $same
    $upToDate[$t.Name] = $same -and $state.Marker["version"] -eq $version -and $state.Marker["commit"] -eq $commit -and $state.Marker["changes"] -eq $changes
}

if ($Status) { Finish 0 }

$changed = @{}

# ---------------------------------------------------------------- rollback
if ($Rollback) {
    foreach ($t in $tools) {
        Say ""
        $lines = Invoke-Jetson @("rollback", $t.Name, $t.Remote)
        $head = $lines | Where-Object { $_ -like "ROLLBACK *" } | Select-Object -First 1
        if ($head -eq "ROLLBACK none") { Say "  $($t.Name): no backup to go back to." "Yellow"; continue }
        $state = Read-State $lines
        Say "  $($t.Name): restored backup '$($head.Substring(9))'  ->  $(Get-VersionText $state.Marker)" "Green"
        $changed[$t.Name] = $true
    }
}

# ---------------------------------------------------------------- deploy
if (-not $Rollback) {
    # Scripts with Windows line endings do not run on the Jetson.
    foreach ($t in $tools) {
        foreach ($p in $t.Paths) {
            if ($p -match '\.(sh|py)$' -and [IO.File]::ReadAllText($p).Contains("`r")) {
                Fail "$p has Windows (CRLF) line endings. Fix with: git checkout -- `"$p`""
            }
        }
    }
    if ($changes -eq "uncommitted") {
        Say ""
        Say "  Note: deploying files that are not committed to git yet:" "Yellow"
        $dirty | ForEach-Object { Say "     $_" "Yellow" }
    }

    foreach ($t in $tools) {
        Say ""
        if ($upToDate[$t.Name] -and -not $Force) { Say "  $($t.Name): already up to date, nothing to copy." "Green"; continue }

        $b = Invoke-Jetson (@("backup", $t.Name, $t.Remote) + $t.Files) | Where-Object { $_ -like "BACKUP *" } | Select-Object -First 1
        if ($b -ne "BACKUP none") { Say "  $($t.Name): old version backed up to $($b.Substring(7))" }

        Invoke-Jetson @("stage", $t.Name) | Out-Null
        & scp -q @sshOpts $t.Paths "${Target}:.deploy_staging/$($t.Name)/" 2>$null
        if ($LASTEXITCODE -ne 0) { Fail "  Copy failed for $($t.Name). The Jetson still has the old files." }

        $staged = Read-State (Invoke-Jetson (@("staged", $t.Name) + $t.Files))
        foreach ($f in $t.Files) {
            if ($staged.Md5[$f] -ne $t.Md5[$f]) { Fail "  $f arrived damaged (md5 mismatch). The Jetson still has the old files - run again." }
        }

        $state = Read-State (Invoke-Jetson (@("install", $t.Name, $t.Remote, $version, $commit, $changes) + $t.Files))
        foreach ($f in $t.Files) {
            if ($state.Md5[$f] -ne $t.Md5[$f]) { Fail "  $f did not install correctly (md5 mismatch). Run with -Rollback to go back." }
        }
        Say "  $($t.Name): installed $(Get-VersionText $state.Marker), $($t.Files.Count) files checked" "Green"
        # Only the version marker changed when the files were already identical: nothing to restart.
        $changed[$t.Name] = -not $sameFiles[$t.Name]
    }
}

# ---------------------------------------------------------------- iperf_web restart
if ($tools.Name -contains "iperf_web" -and ($changed["iperf_web"] -or $Restart)) {
    $run = Invoke-Jetson @("running") | Where-Object { $_ -like "RUNNING *" } | Select-Object -First 1
    Say ""
    if ($Restart) {
        if ($gui -and $env:TG_SUDO) {
            # No terminal: jetson_side.sh reads the password from stdin (sudo -S). Written raw with "\n":
            # a PowerShell pipe would add "\r" to it.
            Say "  Restarting iperf_web ..." "Cyan"
            $psi = New-Object Diagnostics.ProcessStartInfo
            $psi.FileName = "ssh"
            $psi.Arguments = (@("-o", "ConnectTimeout=5", "-o", "LogLevel=ERROR") + $viaOpts + @($Target, "`"bash $remoteTool restart '$IperfWebDir'`"")) -join " "
            $psi.UseShellExecute = $false; $psi.CreateNoWindow = $true
            $psi.RedirectStandardInput = $true; $psi.RedirectStandardOutput = $true; $psi.RedirectStandardError = $true
            $psi.StandardOutputEncoding = New-Object Text.UTF8Encoding($false)
            $p = [Diagnostics.Process]::Start($psi)
            $errTask = $p.StandardError.ReadToEndAsync()
            $bytes = [Text.Encoding]::UTF8.GetBytes($env:TG_SUDO + "`n")
            try { $p.StandardInput.BaseStream.Write($bytes, 0, $bytes.Length); $p.StandardInput.Close() } catch { }
            $badPw = $false
            while ($null -ne ($line = $p.StandardOutput.ReadLine())) {
                Say "    $line" $(if ($line -like "ERROR*") { "Red" } else { "Gray" })
                if ($line -match "sudo password was not accepted") { $badPw = $true }
            }
            $p.WaitForExit()
            if ($badPw -or "$($errTask.Result)" -match "incorrect password|try again|no password") { Emit "sudo_failed" @{} }
            if ($p.ExitCode -ne 0) { Fail "  Restart failed (see above)." }
        } else {
            Say "  Restarting iperf_web. Type the Jetson password for sudo if asked:" "Cyan"
            & ssh -t -o ConnectTimeout=5 -o LogLevel=ERROR @viaOpts $Target "bash $remoteTool restart '$IperfWebDir'"
            if ($LASTEXITCODE -ne 0) { Fail "  Restart failed (see above)." }
        }
    } elseif ($run -ne "RUNNING no") {
        Say "  iperf_web is running the OLD code until it is restarted. Either:" "Yellow"
        Say "    - run this again with -Restart  (asks for the Jetson sudo password), or" "Yellow"
        Say "    - on the Jetson terminal: Ctrl+C, then  sudo bash run_web.sh" "Yellow"
    } else {
        Say "  iperf_web is not running on the Jetson. Start it with -Restart, or on the Jetson: sudo bash run_web.sh"
    }
}
if ($changed["video_stream"]) {
    Say "  video_stream: the next jetson_receiver.bat / jetson_sender.bat run uses the version now on the Jetson."
}

Finish 0
