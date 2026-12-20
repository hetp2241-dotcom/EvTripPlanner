@echo off
REM ============================================================
REM  EV Trip Planner - one-click start for Windows
REM  Creates venv, installs dependencies, launches the website.
REM ============================================================
setlocal
cd /d "%~dp0"

where python >nul 2>nul
if errorlevel 1 (
    echo [ERROR] Python was not found on PATH.
    echo Install Python 3.10+ from https://www.python.org/downloads/
    echo and tick "Add python.exe to PATH" during setup.
    pause
    exit /b 1
)

if not exist venv (
    echo [setup] Creating virtual environment...
    python -m venv venv
    if errorlevel 1 (
        echo [ERROR] Could not create the virtual environment.
        pause
        exit /b 1
    )
)

call venv\Scripts\activate.bat

echo [setup] Installing / checking dependencies...
python -m pip install --upgrade pip --quiet
python -m pip install -r requirements.txt --quiet
if errorlevel 1 (
    echo [ERROR] Dependency installation failed. Check your internet
    echo connection, or run manually:  pip install -r requirements.txt
    pause
    exit /b 1
)

echo [start] Launching EV Trip Planner...
python run_server.py
pause
