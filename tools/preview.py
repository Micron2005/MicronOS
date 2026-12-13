#!/usr/bin/env python3
"""Try the Micron OS desktop in a browser without installing anything.

    python tools/preview.py start     # start, then open http://127.0.0.1:8710
    python tools/preview.py stop      # stop it
    python tools/preview.py status    # is it running?
    python tools/preview.py reset     # stop and wipe the sample workspace

What the preview is: the real Micron OS server and shell, started with
--preview, inside a disposable sandbox at <repo>/.preview/:

    .preview/home     the only folder Files can see (fresh sample data);
                      also HOME for the server, so its settings, lock and
                      Trash live here and never in your real profile
    .preview/apps     a copy of apps/, so uninstalling in the preview never
                      touches the checkout

Guarantees: binds to 127.0.0.1 only (nothing on the network can reach it),
no assistant is loaded even if one is installed on this PC, and power,
sound, terminal and native apps are refused instead of acting on this PC.
It shows the interface; it does NOT prove the OS boots or that native Linux
controls work -- those need the Linux session.

Standard library only. Needs Python 3.11+.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import subprocess
import sys
import time
import urllib.request
import webbrowser
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
BOX = REPO / ".preview"
HOME = BOX / "home"
APPS = BOX / "apps"
PIDFILE = BOX / "server.json"
LOG = BOX / "server.log"
SAMPLE = REPO / "preview" / "sample"


def _health(port: int) -> dict | None:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=1.5) as r:
            return json.loads(r.read())
    except Exception:
        return None


def _alive(pid: int) -> bool:
    if os.name == "nt":
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH", "/FO", "CSV"],
                             capture_output=True, text=True).stdout
        return f'"{pid}"' in out
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _record() -> dict | None:
    try:
        return json.loads(PIDFILE.read_text())
    except (OSError, ValueError):
        return None


def _seed(reset: bool) -> None:
    if reset and HOME.exists():
        shutil.rmtree(HOME)
    if not HOME.exists():
        shutil.copytree(SAMPLE, HOME)
        print(f"Sample workspace created: {HOME}")
    # apps: refresh every app from the checkout, except ones uninstalled in the preview
    uninstalled = HOME / ".micron" / "uninstalled"
    APPS.mkdir(parents=True, exist_ok=True)
    if reset:
        shutil.rmtree(APPS)
        APPS.mkdir()
    for src in (REPO / "apps").iterdir():
        if not (src / "app.json").exists():
            continue
        if (uninstalled / src.name).exists():
            continue
        dest = APPS / src.name
        if dest.exists():
            shutil.rmtree(dest)
        shutil.copytree(src, dest)


def start(port: int, open_browser: bool, reset: bool) -> int:
    rec = _record()
    if rec and _alive(rec["pid"]) and _health(rec["port"]):
        print(f"Already running: http://127.0.0.1:{rec['port']}  (stop: python tools/preview.py stop)")
        return 0
    if _health(port):
        print(f"Port {port} is already in use by something else. Try: python tools/preview.py start --port 8720")
        return 1
    if sys.version_info < (3, 11):
        print("Python 3.11 or newer is needed.")
        return 1
    _seed(reset)
    env = dict(os.environ)
    env.update({
        "HOME": str(HOME), "USERPROFILE": str(HOME),          # server state stays in the sandbox
        "XDG_DATA_HOME": str(HOME / ".local" / "share"),
        "MICRON_FILES_ROOT": str(HOME), "MICRON_APPS_DIR": str(APPS),
        "MICRON_STATE_DIR": str(HOME / ".micron"),
        "MICRON_ASSISTANT_MODULE": "",                        # never an assistant
        "MICRON_PREVIEW": "1", "PYTHONDONTWRITEBYTECODE": "1",
    })
    env.pop("MICRON_ASSISTANT_PATH", None)
    log = open(LOG, "ab")
    kwargs = {}
    if os.name == "nt":
        kwargs["creationflags"] = (subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS
                                   | subprocess.CREATE_NO_WINDOW)
    else:
        kwargs["start_new_session"] = True
    proc = subprocess.Popen([sys.executable, str(REPO / "run_server.py"), "--preview",
                             "--host", "127.0.0.1", "--port", str(port)],
                            cwd=str(REPO), env=env, stdin=subprocess.DEVNULL,
                            stdout=log, stderr=subprocess.STDOUT, **kwargs)
    PIDFILE.write_text(json.dumps({"pid": proc.pid, "port": port}))
    for _ in range(60):
        if proc.poll() is not None:
            print(f"The server exited (code {proc.returncode}). See {LOG}")
            PIDFILE.unlink(missing_ok=True)
            return 1
        if _health(port):
            break
        time.sleep(0.25)
    else:
        print(f"The server did not answer in time. See {LOG}")
        return 1
    url = f"http://127.0.0.1:{port}/"
    print(f"Micron OS preview running: {url}")
    print(f"  files: {HOME}")
    print("  stop:  python tools/preview.py stop")
    if open_browser:
        webbrowser.open(url)
    return 0


def stop() -> int:
    rec = _record()
    if not rec:
        print("The preview is not running.")
        return 0
    pid = rec["pid"]
    if _alive(pid):
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)
        else:
            os.kill(pid, signal.SIGTERM)
        for _ in range(40):
            if not _alive(pid):
                break
            time.sleep(0.1)
    PIDFILE.unlink(missing_ok=True)
    print("Stopped." if not _alive(pid) else f"Could not stop process {pid}.")
    return 0 if not _alive(pid) else 1


def status() -> int:
    rec = _record()
    if rec and _alive(rec["pid"]) and _health(rec["port"]):
        print(f"Running: http://127.0.0.1:{rec['port']}/  (pid {rec['pid']})")
        return 0
    print("Not running.")
    return 1


def main() -> int:
    ap = argparse.ArgumentParser(description="Micron OS browser preview")
    ap.add_argument("command", choices=["start", "stop", "status", "reset"])
    ap.add_argument("--port", type=int, default=8710)
    ap.add_argument("--no-open", action="store_true", help="do not open a browser tab")
    ap.add_argument("--reset", action="store_true", help="start with fresh sample data")
    a = ap.parse_args()
    if a.command == "start":
        return start(a.port, not a.no_open, a.reset)
    if a.command == "stop":
        return stop()
    if a.command == "status":
        return status()
    stop()
    for p in (HOME, APPS):
        if p.exists():
            shutil.rmtree(p)
    print("Sample workspace wiped. Next start makes a fresh one.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
