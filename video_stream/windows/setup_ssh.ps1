# One-time setup on this PC:
#   1. ffmpeg (winget), if missing
#   2. an SSH key + the 'jetson' alias, so no password is needed afterwards
#   3. copies the Jetson scripts (..\jetson) to ~/video_stream on the Jetson
# Asks for the Jetson password ONCE (step 2). Type it within 2 minutes.

param(
    [string]$JetsonIP = "192.168.1.100",
    [string]$User = "nvidia"
)

function Stop-Setup($msg) {
    Write-Host $msg -ForegroundColor Red
    Read-Host "Press Enter to close"
    exit 1
}

Write-Host ""
Write-Host "=== Video stream setup (PC side) ===" -ForegroundColor Cyan

# ---- 0. Jetson reachable? ----
if (-not (Test-Connection -ComputerName $JetsonIP -Count 2 -Quiet -ErrorAction SilentlyContinue)) {
    Stop-Setup "The Jetson ($JetsonIP) does not answer ping. Run iperf_web\windows\setup_network.bat first and check the cable."
}

# ---- 1. ffmpeg ----
Write-Host ""
Write-Host "[1/3] ffmpeg"
$ff = Get-Command ffmpeg -ErrorAction SilentlyContinue
if (-not $ff) {
    $ff = Get-ChildItem "$env:LOCALAPPDATA\Microsoft\WinGet\Packages\Gyan.FFmpeg*" -Recurse -Filter ffmpeg.exe -ErrorAction SilentlyContinue | Select-Object -First 1
}
if ($ff) {
    Write-Host "  already installed" -ForegroundColor Green
} else {
    Write-Host "  installing with winget (about 200 MB) ..."
    winget install --id Gyan.FFmpeg -e --accept-package-agreements --accept-source-agreements
    if ($LASTEXITCODE -ne 0) { Stop-Setup "  ffmpeg install failed. Ask IT, or install it manually from ffmpeg.org." }
    Write-Host "  OK" -ForegroundColor Green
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

ssh -o BatchMode=yes -o ConnectTimeout=5 -o LogLevel=ERROR jetson "true" 2>$null
if ($LASTEXITCODE -eq 0) {
    Write-Host "  passwordless SSH already works" -ForegroundColor Green
} else {
    Write-Host "  Enter the Jetson password for '$User' (characters are not shown):" -ForegroundColor Yellow
    $pub = Get-Content "$key.pub" -Raw
    $pub | ssh -o StrictHostKeyChecking=accept-new "$User@$JetsonIP" "mkdir -p ~/.ssh && chmod 700 ~/.ssh && tr -d '\r' >> ~/.ssh/authorized_keys && chmod 600 ~/.ssh/authorized_keys"
    ssh -o BatchMode=yes -o ConnectTimeout=5 -o LogLevel=ERROR jetson "true" 2>$null
    if ($LASTEXITCODE -ne 0) { Stop-Setup "  Passwordless SSH still fails. Run this again (and type the password quickly)." }
    Write-Host "  OK" -ForegroundColor Green
}

# ---- 3. copy the Jetson scripts ----
Write-Host ""
Write-Host "[3/3] Copying the Jetson scripts to ~/video_stream"
$src = Join-Path (Split-Path $PSScriptRoot -Parent) "jetson"
ssh -o BatchMode=yes -o LogLevel=ERROR jetson "mkdir -p ~/video_stream"
$files = @(Get-ChildItem -Path $src -File | Where-Object { $_.Extension -in @(".py", ".sh") } | ForEach-Object { $_.FullName })
scp -q -o BatchMode=yes $files "jetson:video_stream/"
if ($LASTEXITCODE -ne 0) { Stop-Setup "  Copy failed." }
ssh -o BatchMode=yes -o LogLevel=ERROR jetson "sed -i 's/\r$//' ~/video_stream/*.sh ~/video_stream/*.py; chmod +x ~/video_stream/*.sh ~/video_stream/*.py"
Write-Host "  OK" -ForegroundColor Green

Write-Host ""
Write-Host "Done. Each test:" -ForegroundColor Cyan
Write-Host "  PC -> Jetson:  jetson_receiver.bat, then stream_video.bat" -ForegroundColor Cyan
Write-Host "  Jetson -> PC:  pc_receiver.bat, then jetson_sender.bat" -ForegroundColor Cyan
Read-Host "Press Enter to close"
