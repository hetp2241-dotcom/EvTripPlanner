#!/usr/bin/env python3
"""
EV Trip Planner - one-command launcher.

    python run_server.py

- Checks the Python version and required packages (with a friendly message).
- Picks a free port (default 8000, then 8001... up to 8020).
- Starts the API + website server and opens your browser automatically.

Options
-------
  --port 8000       first port to try
  --no-browser      do not auto-open the browser
  --host 127.0.0.1  bind address (use 0.0.0.0 to share on your LAN)
"""
from __future__ import annotations

import argparse
import importlib.util
import os
import socket
import sys
import threading
import webbrowser

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)

REQUIRED = ["fastapi", "uvicorn", "pydantic", "numpy", "pandas",
            "scipy", "requests"]


def fail(msg: str) -> None:
    print("\n" + "=" * 66)
    print(msg)
    print("=" * 66 + "\n")
    sys.exit(1)


def check_python() -> None:
    v = sys.version_info
    if v < (3, 10):
        fail(f"Python 3.10+ is required (you are running {v.major}.{v.minor}).\n"
             "Install it from https://www.python.org/downloads/\n"
             "and re-run:  python -m venv venv")


def check_packages() -> None:
    missing = [m for m in REQUIRED if importlib.util.find_spec(m) is None]
    if missing:
        fail("Missing Python packages: " + ", ".join(missing) +
             "\n\nInstall them with:\n"
             "    pip install -r requirements.txt\n"
             "(inside your activated virtual environment)")


def pick_port(start: int, tries: int = 20) -> int:
    for port in range(start, start + tries):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    fail(f"No free port found in range {start}-{start + tries}.")


def main() -> None:
    ap = argparse.ArgumentParser(description="EV Trip Planner launcher")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--no-browser", action="store_true")
    args = ap.parse_args()

    check_python()
    check_packages()

    import uvicorn  # after package check

    port = args.port
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind(("127.0.0.1", port))
        except OSError:
            port = pick_port(port)
            print(f"[ev-trip-planner] port {args.port} busy - using {port}")

    url = f"http://{args.host}:{port}"
    print("\n" + "=" * 66)
    print("  EV TRIP PLANNER")
    print(f"  Website + API : {url}")
    print(f"  API docs      : {url}/docs")
    print("  Stop server   : Ctrl+C")
    print("=" * 66 + "\n")

    if not args.no_browser:
        threading.Timer(1.6, lambda: webbrowser.open(
            f"http://127.0.0.1:{port}")).start()

    uvicorn.run("backend.main:app", host=args.host, port=port,
                log_level="info")


if __name__ == "__main__":
    main()
