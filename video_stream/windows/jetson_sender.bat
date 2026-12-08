@echo off
rem The Jetson sends video to this PC (file, CSI/USB camera or test pattern).
rem Start pc_receiver.bat first.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0jetson_sender.ps1" %*
