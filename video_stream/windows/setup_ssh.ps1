# One-time setup on this PC:
#   1. ffmpeg (winget), if missing
#   2. an SSH key + the 'jetson' alias, so no password is needed afterwards
#   3. copies the Jetson scripts (..\jetson) to ~/video_stream on the Jetson
# Asks for the Jetson password ONCE (step 2). Type it within 2 minutes.

#   setup_ssh.bat                     tries 192.168.1.100, then the management address 10.99.0.2
#   setup_ssh.bat -JetsonIP <ip>      only this address
# The management address is on the Jetson in every profile of setup_network.bat (direct cable), also
# when its last profile was RF and 192.168.1.100 is gone.

param(
    [string]$JetsonIP = "",
    [string]$User = "nvidia"
)
$lanIP = "192.168.1.100"
$mgmtIP = "10.99.0.2"

function Stop-Setup($msg) {
    Write-Host $msg -ForegroundColor Red
    Read-Host "Press Enter to close"
    exit 1
}

Write-Host ""
Write-Host "=== Video stream setup (PC side) ===" -ForegroundColor Cyan

# ---- 0. Jetson reachable? ----
$candidates = if ($JetsonIP) { @($JetsonIP) } else { @($lanIP, $mgmtIP) }
$found = $null
foreach ($c in $candidates) {
    if (Test-Connection -ComputerName $c -Count 2 -Quiet -ErrorAction SilentlyContinue) { $found = $c; break }
}
if (-not $found) {
    Stop-Setup "The Jetson does not answer ping ($($candidates -join ', ')). Run iperf_web\windows\setup_network.bat first and check the cable."
}
$JetsonIP = $found
if ($JetsonIP -eq $mgmtIP -and $candidates.Count -gt 1) {
    Write-Host "  Jetson at $JetsonIP (management address; $lanIP does not answer)" -ForegroundColor Green
} else {
    Write-Host "  Jetson at $JetsonIP" -ForegroundColor Green
}
# Every ssh/scp below goes to the address that answered, also when an existing 'jetson' alias has another one.
$hostOpt = @("-o", "HostName=$JetsonIP")

# ---- 1. ffmpeg ----
# Only the video needs it (iperf and setup_network do not), so a missing ffmpeg does not stop the SSH setup.
Write-Host ""
Write-Host "[1/3] ffmpeg"
$bundled = Join-Path $PSScriptRoot "..\..\tools\ffmpeg\ffmpeg.exe"
$ff = Get-Command ffmpeg -ErrorAction SilentlyContinue
if (-not $ff) {
    $ff = Get-ChildItem "$env:LOCALAPPDATA\Microsoft\WinGet\Packages\Gyan.FFmpeg*" -Recurse -Filter ffmpeg.exe -ErrorAction SilentlyContinue | Select-Object -First 1
}
if (Test-Path $bundled) {
    Write-Host "  found in this folder: tools\ffmpeg (no install needed)" -ForegroundColor Green
} elseif ($ff) {
    Write-Host "  already installed" -ForegroundColor Green
} elseif (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
    Write-Host "  not found, and winget is not available. The video needs ffmpeg: copy tools\ffmpeg from a PC that has it." -ForegroundColor Yellow
    Write-Host "  Continuing with the SSH setup." -ForegroundColor Yellow
} else {
    Write-Host "  not in tools\ffmpeg; installing with winget (about 200 MB, needs internet) ..."
    winget install --id Gyan.FFmpeg -e --accept-package-agreements --accept-source-agreements
    if ($LASTEXITCODE -ne 0) {
        Write-Host "  ffmpeg install failed (no internet?). The video needs ffmpeg: copy tools\ffmpeg from a PC that has it." -ForegroundColor Yellow
        Write-Host "  Continuing with the SSH setup." -ForegroundColor Yellow
    } else {
        Write-Host "  OK" -ForegroundColor Green
    }
}

# ---- 2. SSH key + alias ----
Write-Host ""
Write-Host "[2/3] SSH key for the Jetson"
$sshDir = "$env:USERPROFILE\.ssh"
$key = "$sshDir\id_jetson"
if (-not (Test-Path $sshDir)) { New-Item -ItemType Directory -Path $sshDir | Out-Null }
if (-not (Test-Path $key)) {
    ssh-keygen -t ed25519 -f $key -N '""' -C "pc-to-jetson" -q
    Write-Host "  key created: $key"
}
$cfg = "$sshDir\config"
if (-not ((Test-Path $cfg) -and (Select-String -Path $cfg -Pattern "^\s*Host\s+jetson\s*$" -Quiet))) {
    $block = @"

Host jetson
    HostName $JetsonIP
    User $User
    IdentityFile ~/.ssh/id_jetson
    IdentitiesOnly yes
    ServerAliveInterval 15
"@
    Add-Content -Path $cfg -Value $block -Encoding ascii
    Write-Host "  alias 'jetson' added to $cfg"
}

ssh -o BatchMode=yes -o ConnectTimeout=5 -o LogLevel=ERROR @hostOpt jetson "true" 2>$null
if ($LASTEXITCODE -eq 0) {
    Write-Host "  passwordless SSH already works" -ForegroundColor Green
} else {
    Write-Host "  Enter the Jetson password for '$User' (characters are not shown):" -ForegroundColor Yellow
    $pub = Get-Content "$key.pub" -Raw
    $pub | ssh -o StrictHostKeyChecking=accept-new "$User@$JetsonIP" "mkdir -p ~/.ssh && chmod 700 ~/.ssh && tr -d '\r' >> ~/.ssh/authorized_keys && chmod 600 ~/.ssh/authorized_keys"
    ssh -o BatchMode=yes -o ConnectTimeout=5 -o LogLevel=ERROR @hostOpt jetson "true" 2>$null
    if ($LASTEXITCODE -ne 0) { Stop-Setup "  Passwordless SSH still fails. Run this again (and type the password quickly)." }
    Write-Host "  OK" -ForegroundColor Green
}

# ---- 3. copy the Jetson scripts ----
Write-Host ""
Write-Host "[3/3] Copying the Jetson scripts to ~/video_stream"
$src = Join-Path (Split-Path $PSScriptRoot -Parent) "jetson"
ssh -o BatchMode=yes -o LogLevel=ERROR @hostOpt jetson "mkdir -p ~/video_stream"
$files = @(Get-ChildItem -Path $src -File | Where-Object { $_.Extension -in @(".py", ".sh") } | ForEach-Object { $_.FullName })
scp -q -o BatchMode=yes @hostOpt $files "jetson:video_stream/"
if ($LASTEXITCODE -ne 0) { Stop-Setup "  Copy failed." }
ssh -o BatchMode=yes -o LogLevel=ERROR @hostOpt jetson "sed -i 's/\r$//' ~/video_stream/*.sh ~/video_stream/*.py; chmod +x ~/video_stream/*.sh ~/video_stream/*.py"
Write-Host "  OK" -ForegroundColor Green

Write-Host ""
Write-Host "Done. Each test:" -ForegroundColor Cyan
Write-Host "  PC -> Jetson:  jetson_receiver.bat, then stream_video.bat" -ForegroundColor Cyan
Write-Host "  Jetson -> PC:  pc_receiver.bat, then jetson_sender.bat" -ForegroundColor Cyan
Read-Host "Press Enter to close"
