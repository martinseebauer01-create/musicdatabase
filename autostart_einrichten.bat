@echo off
rem Notenarchiv bei jeder Anmeldung an diesem PC unsichtbar im Hintergrund starten
cd /d "%~dp0"
python -m pip install -q -r requirements.txt
for /f "delims=" %%p in ('where pythonw') do (set "PYW=%%p" & goto gefunden)
echo pythonw.exe wurde nicht gefunden - ist Python installiert?
pause & exit /b 1
:gefunden
powershell -NoProfile -Command "$l = (New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Startup') + '\Notenarchiv.lnk'); $l.TargetPath = $env:PYW; $l.Arguments = '\"%~dp0server.py\"'; $l.WorkingDirectory = '%~dp0'; $l.Description = 'Notenarchiv-Server'; $l.Save()"
start "" "%PYW%" "%~dp0server.py"
echo.
echo Fertig: Das Notenarchiv startet ab jetzt automatisch bei der Anmeldung
echo und laeuft schon jetzt im Hintergrund:  http://localhost:5000
echo Protokoll: daten\server.log      Entfernen: autostart_entfernen.bat
pause
