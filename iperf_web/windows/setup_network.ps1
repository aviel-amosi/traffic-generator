# One-time setup of this PC for the direct cable to the Jetson:
#   1. static IP 192.168.1.180/24 on the wired adapter you choose
#   2. firewall rules: iperf3 port 5201 (TCP+UDP) and ping
# Run setup_network.bat (it asks for administrator rights).

param(
    [string]$IP = "192.168.1.180",
    [int]$Prefix = 24,
    [int]$Port = 5201,
    [string]$JetsonIP = "192.168.1.100"
)

$principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Write-Host "Asking for administrator rights..."
    try {
        Start-Process powershell -Verb RunAs -ArgumentList @(
            "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "`"$PSCommandPath`"",
            "-IP", $IP, "-Prefix", $Prefix, "-Port", $Port, "-JetsonIP", $JetsonIP)
    } catch {
        Write-Host "Administrator rights are required. Nothing was changed." -ForegroundColor Red
        Read-Host "Press Enter to close"
    }
    exit
}

function Stop-Setup($msg) {
    Write-Host $msg -ForegroundColor Red
    Read-Host "Press Enter to close"
    exit 1
}

Write-Host ""
Write-Host "=== Network setup for the Jetson cable ===" -ForegroundColor Cyan
Write-Host ""

# ---- 1. choose the wired adapter ----
$adapters = @(Get-NetAdapter -Physical -ErrorAction SilentlyContinue | Where-Object {
    $_.Status -eq "Up" -and $_.InterfaceDescription -notmatch "Wi-?Fi|Wireless|WLAN|Bluetooth"
})
if ($adapters.Count -eq 0) {
    Stop-Setup "No connected wired adapter was found. Plug in the cable to the Jetson (and power it on), then run this again."
}

for ($i = 0; $i -lt $adapters.Count; $i++) {
    $a = $adapters[$i]
    $cur = (Get-NetIPAddress -InterfaceIndex $a.ifIndex -AddressFamily IPv4 -ErrorAction SilentlyContinue |
            Select-Object -ExpandProperty IPAddress) -join ", "
    Write-Host ("  [{0}] {1,-18} {2}  ({3}, now: {4})" -f ($i + 1), $a.Name, $a.InterfaceDescription, $a.LinkSpeed, $cur)
}
Write-Host ""
if ($adapters.Count -eq 1) {
    $choice = Read-Host "Use adapter [1] for the Jetson? (Y/N)"
    if ($choice -notmatch "^[Yy]") { Stop-Setup "Cancelled. Nothing was changed." }
    $adapter = $adapters[0]
} else {
    $choice = Read-Host "Which adapter is the cable to the Jetson? Enter its number"
    $n = 0
    if (-not [int]::TryParse($choice, [ref]$n) -or $n -lt 1 -or $n -gt $adapters.Count) {
        Stop-Setup "Invalid choice. Nothing was changed."
    }
    $adapter = $adapters[$n - 1]
}
$alias = $adapter.Name

# A different adapter already on the same subnet would confuse routing.
$subnet = ($IP -split "\.")[0..2] -join "."
$clash = Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
         Where-Object { $_.IPAddress -like "$subnet.*" -and $_.InterfaceIndex -ne $adapter.ifIndex }
if ($clash) {
    Write-Host ""
    Write-Host ("Warning: adapter '{0}' already has {1}, on the same subnet ({2}.x)." -f $clash[0].InterfaceAlias, $clash[0].IPAddress, $subnet) -ForegroundColor Yellow
    Write-Host "The test may go through the wrong adapter. Ask for help choosing a different subnet." -ForegroundColor Yellow
    $go = Read-Host "Continue anyway? (Y/N)"
    if ($go -notmatch "^[Yy]") { Stop-Setup "Cancelled. Nothing was changed." }
}

# ---- 2. static IP ----
Write-Host ""
Write-Host "Setting $IP/$Prefix on '$alias' ..."
try {
    Set-NetIPInterface -InterfaceIndex $adapter.ifIndex -Dhcp Disabled -ErrorAction Stop
    Get-NetIPAddress -InterfaceIndex $adapter.ifIndex -AddressFamily IPv4 -ErrorAction SilentlyContinue |
        Remove-NetIPAddress -Confirm:$false -ErrorAction SilentlyContinue
    Get-NetRoute -InterfaceIndex $adapter.ifIndex -AddressFamily IPv4 -DestinationPrefix "0.0.0.0/0" -ErrorAction SilentlyContinue |
        Remove-NetRoute -Confirm:$false -ErrorAction SilentlyContinue
    New-NetIPAddress -InterfaceIndex $adapter.ifIndex -IPAddress $IP -PrefixLength $Prefix -ErrorAction Stop | Out-Null
    Write-Host "  OK" -ForegroundColor Green
} catch {
    Stop-Setup ("  Failed: " + $_.Exception.Message)
}

# ---- 3. firewall ----
Write-Host "Opening the firewall for iperf3 (port $Port TCP+UDP) and ping ..."
try {
    foreach ($proto in @("TCP", "UDP")) {
        $name = "iperf3 $proto $Port"
        Get-NetFirewallRule -DisplayName $name -ErrorAction SilentlyContinue | Remove-NetFirewallRule
        New-NetFirewallRule -DisplayName $name -Direction Inbound -Protocol $proto -LocalPort $Port `
            -Action Allow -Profile Any -ErrorAction Stop | Out-Null
    }
    $name = "iperf3 ping (ICMPv4)"
    Get-NetFirewallRule -DisplayName $name -ErrorAction SilentlyContinue | Remove-NetFirewallRule
    New-NetFirewallRule -DisplayName $name -Direction Inbound -Protocol ICMPv4 -IcmpType 8 `
        -Action Allow -Profile Any -ErrorAction Stop | Out-Null
    Write-Host "  OK" -ForegroundColor Green
} catch {
    Write-Host ("  Failed: " + $_.Exception.Message) -ForegroundColor Red
    Write-Host "  A company policy may manage the firewall - ask IT to allow port $Port." -ForegroundColor Yellow
}

# ---- 4. check the Jetson ----
Write-Host ""
Write-Host "Checking the Jetson ($JetsonIP) ..."
Start-Sleep -Seconds 2
if (Test-Connection -ComputerName $JetsonIP -Count 2 -Quiet -ErrorAction SilentlyContinue) {
    Write-Host "  The Jetson answers. Open http://${JetsonIP}:8080 in the browser." -ForegroundColor Green
} else {
    Write-Host "  No answer yet. Run setup_network.sh on the Jetson, then try again:" -ForegroundColor Yellow
    Write-Host "    ping $JetsonIP"
}
Write-Host ""
Write-Host "Done. Next: double-click start_server.bat." -ForegroundColor Cyan
Read-Host "Press Enter to close"
