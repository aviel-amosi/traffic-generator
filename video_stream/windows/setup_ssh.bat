@echo off
rem One-time setup: ffmpeg, passwordless SSH to the Jetson, and copying the Jetson scripts.
rem Asks for the Jetson password once.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup_ssh.ps1" %*
