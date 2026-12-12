@echo off
title Sonos S1 Web Remote
cd /d "%~dp0"
python sonos_remote.py --open
if errorlevel 1 pause
