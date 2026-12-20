#!/usr/bin/env bash
# ============================================================
#  EV Trip Planner - one-click start for macOS / Linux
# ============================================================
set -e
cd "$(dirname "$0")"

PY=python3
if ! command -v $PY >/dev/null 2>&1; then
    echo "[ERROR] python3 not found. Install Python 3.10+ first."
    exit 1
fi

if [ ! -d venv ]; then
    echo "[setup] Creating virtual environment..."
    $PY -m venv venv
fi

source venv/bin/activate

echo "[setup] Installing / checking dependencies..."
python -m pip install --upgrade pip --quiet
python -m pip install -r requirements.txt --quiet

echo "[start] Launching EV Trip Planner..."
python run_server.py
