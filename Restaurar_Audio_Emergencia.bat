@echo off
cd /d "%~dp0"
if exist "LSDMix.exe" (
    start "" "LSDMix.exe" --restore-audio
) else if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" run.py --restore-audio
) else (
    python run.py --restore-audio
)
