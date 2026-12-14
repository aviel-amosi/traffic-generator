@echo off
rem Builds app\obj\TrafficGenerator.exe (optional - TrafficGenerator.bat runs the app without it).
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0build.ps1" %*
if errorlevel 1 pause
