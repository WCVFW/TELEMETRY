"""Run the whole system with one command:

    python run.py

What it does
  1. installs missing libraries (first time only)
  2. starts the FastAPI backend on a free port
  3. creates 2 hours of past data on the first run, so the history views are not empty
  4. opens the dashboard in the browser
  5. starts the simulator (press ENTER in this window to inject a spike, Ctrl+C to stop everything)

Options
    python run.py --backfill 24       create 24 hours of past data first (for the 24-hour view / benchmark)
    python run.py --spike-every 60    inject a random spike about every 60 seconds
    python run.py --interval 0.5      send readings twice per second
    python run.py --no-browser        do not open the browser
"""
from __future__ import annotations

import argparse
import json
import signal
import socket
import subprocess
import sys
import time
import urllib.request
import webbrowser
from pathlib import Path

HERE = Path(__file__).resolve().parent
PORTS = (8000, 8001, 8002, 8003)


def ensure_libraries() -> None:
    try:
        import duckdb, fastapi, numpy, pandas, uvicorn  # noqa: F401
    except ImportError:
        print("Installing required libraries (one time)...")
        subprocess.check_call([sys.executable, "-m", "pip", "install", "-r", str(HERE / "requirements.txt")])


def health(port: int) -> dict | None:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=1) as r:
            data = json.loads(r.read())
            return data if data.get("app") == "telemetry-engine" else None
    except Exception:
        return None


def existing_server() -> int | None:
    """Reuse a server that is already running (two servers cannot share one database file)."""
    return next((p for p in PORTS if health(p)), None)


def free_port() -> int:
    for port in (*PORTS, 0):  # 0 = let the operating system choose
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", port))
                return s.getsockname()[1]
            except OSError:
                continue
    raise RuntimeError("no free port")


def wait_until_ready(port: int, seconds: int = 30) -> dict | None:
    for _ in range(seconds * 4):
        info = health(port)
        if info:
            return info
        time.sleep(0.25)
    return None


def main() -> None:
    p = argparse.ArgumentParser(description="Start backend + simulator + dashboard")
    p.add_argument("--backfill", type=float, default=None, help="hours of past data to create before going live")
    p.add_argument("--interval", type=float, default=1.0, help="seconds between readings")
    p.add_argument("--spike-every", type=float, default=0, help="automatic spike about every N seconds (0 = off)")
    p.add_argument("--no-browser", action="store_true")
    args = p.parse_args()

    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
    ensure_libraries()

    server = sim = None
    port = existing_server()
    if port:
        print(f"A server is already running on port {port}, using it.")
    else:
        port = free_port()
        server = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port),
             "--log-level", "warning"],
            cwd=HERE,
        )
    try:
        info = wait_until_ready(port)
        if not info:
            print("The server did not start. Check the messages above.")
            return
        url = f"http://127.0.0.1:{port}"
        print(f"\n  Dashboard : {url}\n  API docs  : {url}/docs\n  Benchmark : {url}/benchmark\n")

        backfill = args.backfill
        if backfill is None:
            backfill = 2 if info["stored_readings"] == 0 else 0  # first run only
        sim_cmd = [sys.executable, "simulator.py", "--url", f"{url}/metrics", "--interval", str(args.interval)]
        if backfill:
            subprocess.check_call(sim_cmd + ["--backfill", str(backfill), "--no-live"], cwd=HERE)
        if not args.no_browser:
            webbrowser.open(url)
        sim = subprocess.Popen(sim_cmd + ["--spike-every", str(args.spike_every)], cwd=HERE)
        sim.wait()
    except KeyboardInterrupt:
        pass
    finally:
        for proc in (sim, server):
            if proc and proc.poll() is None:
                proc.terminate()
        print("\nStopped.")


if __name__ == "__main__":
    main()
