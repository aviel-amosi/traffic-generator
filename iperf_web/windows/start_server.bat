@echo off
rem iperf3 server for the Jetson web UI. Keep this window open while testing.
cd /d "%~dp0"
title iperf3 server - port 5201
if not exist iperf3.exe (
    echo iperf3.exe was not found next to this file.
    pause
    exit /b 1
)
echo ============================================================
echo  iperf3 server is listening on port 5201.
echo  Now open the web page from the Jetson:  http://192.168.1.100:8080
echo  To stop: close this window (or press Ctrl+C).
echo ============================================================
echo.
iperf3.exe -s -p 5201 -f m
echo.
echo iperf3 stopped.
pause
