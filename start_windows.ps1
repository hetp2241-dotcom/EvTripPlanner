# ============================================================
#  EV Trip Planner - one-click start for Windows (PowerShell)
# ============================================================
$ErrorActionPreference = "Stop"
Set-Location -Path $PSScriptRoot

$python = Get-Command python -ErrorAction SilentlyContinue
if (-not $python) {
    Write-Host "[ERROR] Python was not found on PATH." -ForegroundColor Red
    Write-Host "Install Python 3.10+ from https://www.python.org/downloads/"
    Write-Host "and tick 'Add python.exe to PATH' during setup."
    Read-Host "Press Enter to exit"
    exit 1
}

if (-not (Test-Path "venv")) {
    Write-Host "[setup] Creating virtual environment..."
    python -m venv venv
}

& ".\venv\Scripts\Activate.ps1"

Write-Host "[setup] Installing / checking dependencies..."
python -m pip install --upgrade pip --quiet
python -m pip install -r requirements.txt --quiet

Write-Host "[start] Launching EV Trip Planner..."
python run_server.py
