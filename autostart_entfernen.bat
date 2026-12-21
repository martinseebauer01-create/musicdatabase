@echo off
rem Autostart entfernen und den laufenden Hintergrund-Server beenden
del "%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\Notenarchiv.lnk" 2>nul
powershell -NoProfile -Command "Get-CimInstance Win32_Process -Filter \"Name='pythonw.exe'\" | Where-Object { $_.CommandLine -like '*server.py*' } | ForEach-Object { Stop-Process -Id $_.ProcessId }"
echo Autostart entfernt, Server beendet.
pause
