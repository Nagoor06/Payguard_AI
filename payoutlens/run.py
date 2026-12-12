"""Single-command setup and launch. Only the project virtual environment is modified."""

import argparse
import hashlib
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import venv
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VENV = ROOT / ".venv"
PYTHON = VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
REQUIREMENTS = ROOT / "requirements.txt"


def prepare():
    if sys.version_info < (3, 11) or sys.version_info >= (3, 15):
        raise SystemExit("Use 64-bit Python 3.11 through 3.14. Python 3.12 is recommended.")
    if not PYTHON.exists():
        print("Creating a project environment...", flush=True)
        venv.EnvBuilder(with_pip=True).create(VENV)
    checksum = hashlib.sha256(REQUIREMENTS.read_bytes()).hexdigest()
    marker = VENV / "installed.txt"
    if not marker.exists() or marker.read_text() != checksum:
        print(
            "Installing dependencies for the first launch. This needs internet access.", flush=True
        )
        subprocess.run(
            [
                str(PYTHON),
                "-m",
                "pip",
                "install",
                "--disable-pip-version-check",
                "-r",
                str(REQUIREMENTS),
            ],
            cwd=ROOT,
            check=True,
        )
        marker.write_text(checksum)


def free_port():
    preferred = int(os.getenv("PAYOUT_PORT", "8080"))
    for offset in range(20):
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", preferred + offset))
                return s.getsockname()[1]
            except OSError:
                continue
    raise SystemExit("Set PAYOUT_PORT to a free local port and try again.")


def open_after_start(url):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for i in range(150):
        try:
            with opener.open(url + "/api/health", timeout=1):
                webbrowser.open(url)
                return
        except OSError:
            time.sleep(0.35)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="PayoutLens launcher")
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--install-only", action="store_true")
    options = parser.parse_args()
    prepare()
    if options.install_only:
        raise SystemExit(0)
    port = free_port()
    url = f"http://127.0.0.1:{port}"
    print(f"\nPayoutLens  {url}\nInteractive API  {url}/docs\nPress Ctrl+C to stop.\n", flush=True)
    if not options.no_browser:
        threading.Thread(target=open_after_start, args=(url,), daemon=True).start()
    try:
        raise SystemExit(
            subprocess.call(
                [str(PYTHON), "app.py"], cwd=ROOT, env={**os.environ, "PAYOUT_PORT": str(port)}
            )
        )
    except KeyboardInterrupt:
        pass
