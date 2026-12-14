# Traffic Generator - opens the app (started by TrafficGenerator.bat in the repo root).
#
# Compiles app\src\*.cs in memory with the C# compiler that comes with Windows (.NET Framework 4.x)
# and runs it; the interface is served from app\web. Nothing has to be installed, and no Python.
#
#   TrafficGenerator.bat                            normal: opens the window
#   TrafficGenerator.bat --no-window --port 18766   only the local server (tests)
$ErrorActionPreference = "Stop"
$here = $PSScriptRoot
$repo = Split-Path $here -Parent

function Show-Error([string]$text) {
    try {
        Add-Type -AssemblyName System.Windows.Forms
        [void][Windows.Forms.MessageBox]::Show($text, "Traffic Generator", "OK", "Error")
    } catch { Write-Host $text -ForegroundColor Red }
    try {
        $dir = Join-Path $env:LOCALAPPDATA "TrafficGenerator"
        New-Item -ItemType Directory -Force -Path $dir | Out-Null
        Add-Content -Path (Join-Path $dir "app.log") -Value ((Get-Date -Format "yyyy-MM-dd HH:mm:ss ") + $text) -Encoding UTF8
    } catch { }
}

try {
    $sources = @(Get-ChildItem (Join-Path $here "src") -Filter *.cs | Sort-Object Name | ForEach-Object { $_.FullName })
    Add-Type -Path $sources -ReferencedAssemblies System.Web.Extensions, System.Windows.Forms, System.Core, System.Drawing
} catch {
    Show-Error ("Traffic Generator could not be prepared:`n`n" + $_.Exception.Message)
    exit 1
}

# The defaults first: arguments given to the .bat come after them and win.
$appArgs = @("--root", $repo, "--web", (Join-Path $here "web")) + @($args | ForEach-Object { [string]$_ })
exit ([TrafficGenerator.Launcher]::Run([string[]]$appArgs))
