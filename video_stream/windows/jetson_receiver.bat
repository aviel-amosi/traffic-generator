@echo off
rem Start the video receiver on the Jetson (over SSH) and show its live stats here.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0jetson_receiver.ps1" %*
