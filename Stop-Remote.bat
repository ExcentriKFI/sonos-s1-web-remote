@echo off
rem Stops the Sonos S1 Web Remote running in the background.
powershell -NoProfile -Command "Get-CimInstance Win32_Process -Filter \"Name like 'python%%'\" | Where-Object { $_.CommandLine -match 'sonos_remote\.py' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }"
echo Remote stopped.
timeout /t 3 >nul
