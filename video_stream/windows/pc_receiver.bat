@echo off
rem Receive and show the video the Jetson sends (jetson_sender.bat), with live stats.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0pc_receiver.ps1" %*
