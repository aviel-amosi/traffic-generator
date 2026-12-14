@echo off
rem Traffic Generator: one window for network setup, the iperf server, the test page and the Jetson tools.
rem Runs app\TrafficGenerator.ps1 without a console window. The other .bat files keep working as before.
start "" powershell -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "%~dp0app\TrafficGenerator.ps1" %*
