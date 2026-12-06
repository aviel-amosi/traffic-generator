@echo off
rem Copy the current version of the Jetson scripts to the Jetson (backs up the old version first).
rem   deploy_jetson.bat -Status     compare only        deploy_jetson.bat -Rollback   previous version
rem   deploy_jetson.bat -Restart    also restart iperf_web (asks for the Jetson sudo password)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0deploy_jetson.ps1" %*
