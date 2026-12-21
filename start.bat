@echo off
rem Notenarchiv starten (Fenster offen lassen, solange es laufen soll)
cd /d "%~dp0"
python -m pip install -q -r requirements.txt
start "" http://localhost:5000
python server.py
pause
