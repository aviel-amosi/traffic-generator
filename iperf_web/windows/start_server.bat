@echo off
rem Starts a test: iperf_web on the Jetson, the page in the browser on both sides (start_server.ps1),
rem then the iperf3 server on this PC. Keep this window open while testing.
rem   start_server.bat              everything
rem   start_server.bat -NoBrowser   without opening the browsers
cd /d "%~dp0"
title iperf3 server - port 5201
if not exist iperf3.exe (
    echo iperf3.exe was not found next to this file.
    pause
    exit /b 1
)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start_server.ps1" %*
echo.
echo ============================================================
echo  iperf3 server is listening on port 5201.
echo  To stop: close this window (or press Ctrl+C).
echo ============================================================
echo.
iperf3.exe -s -p 5201 -f m
echo.
echo iperf3 stopped.
pause
