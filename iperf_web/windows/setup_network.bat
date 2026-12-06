@echo off
rem One-time setup: static IP on the cable to the Jetson + firewall rules.
rem Asks for administrator rights (UAC).
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup_network.ps1"
