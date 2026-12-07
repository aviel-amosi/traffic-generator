@echo off
rem Network setup PC <-> Jetson: connect, exchange information, choose LAN / RF / last run, apply, verify.
rem Asks for administrator rights (UAC) and for the Jetson's sudo password.
rem   setup_network.bat               interactive
rem   setup_network.bat -Profile lan  no menu (lan, rf or last)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup_network.ps1" %*
