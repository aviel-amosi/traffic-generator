@echo off
rem Stream a video file from this PC to the Jetson (MPEG-TS in RTP, UDP port 5004).
rem Start jetson_receiver.bat first.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0stream_video.ps1" %*
