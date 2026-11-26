@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" goto setup
if not exist "engine\stockfish\stockfish-windows-*.exe" goto setup
".venv\Scripts\python.exe" -c "import chess, numpy, PIL, tkinter" >nul 2>&1
if errorlevel 1 goto setup
goto launch

:setup
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup.ps1"
if errorlevel 1 (
    pause
    exit /b 1
)

:launch
start "" "%~dp0.venv\Scripts\pythonw.exe" "%~dp0app.py"
