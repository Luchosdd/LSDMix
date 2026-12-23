@echo off
cd /d "%~dp0"
if exist "%~dp0.venv\Scripts\pythonw.exe" (
    start "" /D "%~dp0" "%~dp0.venv\Scripts\pythonw.exe" "%~dp0run.py" %*
    exit /b 0
)
echo [ERROR] No se encontro .venv en LSDMix.
pause
exit /b 1
