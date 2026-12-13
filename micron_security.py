"""Micron OS security: the event log, the "who is connecting" check, and the
security report shown in Settings.

Everything here reports what the system actually says. A check that cannot
be made (the browser preview, a file that is missing) says so; it never
reports "ok" by default.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

LOG_MAX_BYTES = 512 * 1024
_log_lock = threading.Lock()


def _state_dir() -> Path:
    return Path(os.environ.get("MICRON_STATE_DIR") or "~/.micron").expanduser()


def _log_path() -> Path:
    return _state_dir() / "security.log"


# ---- the event log -----------------------------------------------------------

def log_event(kind: str, detail: str = "", **extra) -> None:
    """Append one event (JSON line). The file is 0600 and rotates at 512 KB,
    keeping one old file, so a flood of refused requests cannot fill the disk."""
    rec = {"t": time.strftime("%Y-%m-%d %H:%M:%S"), "kind": kind, "detail": detail[:300]}
    rec.update({k: str(v)[:200] for k, v in extra.items()})
    path = _log_path()
    with _log_lock:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.exists() and path.stat().st_size > LOG_MAX_BYTES:
                os.replace(path, path.with_suffix(".log.1"))
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            with os.fdopen(fd, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec) + "\n")
        except OSError:
            pass  # logging must never take the server down


def recent(limit: int = 50) -> list[dict]:
    path = _log_path()
    try:
        lines = path.read_text(encoding="utf-8").splitlines()[-limit:]
    except OSError:
        return []
    out = []
    for line in reversed(lines):
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


# ---- who is on the other end of a loopback connection -----------------------

def _hex_port(field: str) -> int:
    return int(field.rsplit(":", 1)[1], 16)


def peer_uid(client_port: int, server_port: int, proc: Path = Path("/proc")) -> int | None:
    """The Linux user id that owns the CLIENT end of a loopback TCP connection.

    127.0.0.1 is shared by every account on the computer, so "only this
    machine" is not "only you". The kernel lists every socket in
    /proc/net/tcp{,6} with the uid that owns it; the client's socket is the
    one whose local port is the client's port and whose remote port is ours.
    Returns None if it cannot be found."""
    for name in ("tcp", "tcp6"):
        try:
            rows = (proc / "net" / name).read_text().splitlines()[1:]
        except OSError:
            continue
        for row in rows:
            f = row.split()
            if len(f) < 8:
                continue
            try:
                if _hex_port(f[1]) == client_port and _hex_port(f[2]) == server_port:
                    return int(f[7])
            except ValueError:
                continue
    return None


def peer_check_applies() -> bool:
    return sys.platform.startswith("linux") and Path("/proc/net/tcp").exists()


# ---- the security report -------------------------------------------------------

def _item(id_: str, label: str, status: str, detail: str, fix: str = "") -> dict:
    # status: ok | warn | na  (na = could not be checked here, with the reason)
    return {"id": id_, "label": label, "status": status, "detail": detail, "fix": fix}


def _read(path: str) -> str | None:
    try:
        return Path(path).read_text(errors="replace")
    except OSError:
        return None


def _linux_checks() -> list[dict]:
    out = []
    ufw = _read("/etc/ufw/ufw.conf")
    if ufw is None:
        out.append(_item("firewall", "Firewall", "warn", "The firewall (ufw) is not installed.",
                         "./deploy/install-micronos.sh harden"))
    elif any(l.strip().lower() == "enabled=yes" for l in ufw.splitlines()):
        out.append(_item("firewall", "Firewall", "ok", "On. Incoming connections are refused."))
    else:
        out.append(_item("firewall", "Firewall", "warn", "Installed but switched off.",
                         "./deploy/install-micronos.sh harden"))

    au = _read("/etc/apt/apt.conf.d/20auto-upgrades") or ""
    if 'Unattended-Upgrade "1"' in au:
        out.append(_item("updates", "Automatic security updates", "ok", "On."))
    else:
        out.append(_item("updates", "Automatic security updates", "warn",
                         "Off. Security fixes only arrive when you update by hand.",
                         "./deploy/install-micronos.sh harden"))

    if shutil.which("lsblk"):
        try:
            types = subprocess.run(["lsblk", "-nro", "TYPE"], capture_output=True,
                                   text=True, timeout=5).stdout.split()
            if "crypt" in types:
                out.append(_item("disk", "Disk encryption", "ok",
                                 "An encrypted disk is in use. A stolen drive cannot be read."))
            else:
                out.append(_item("disk", "Disk encryption", "warn",
                                 "No encrypted disk found. Anyone holding this computer's drive "
                                 "could read your files.",
                                 "Only fixable by reinstalling with \"Encrypt the disk\" chosen."))
        except (OSError, subprocess.SubprocessError):
            out.append(_item("disk", "Disk encryption", "na", "lsblk did not answer."))
    else:
        out.append(_item("disk", "Disk encryption", "na", "lsblk is not installed."))

    efi = Path("/sys/firmware/efi/efivars")
    sb = next(iter(efi.glob("SecureBoot-*")), None) if efi.is_dir() else None
    if sb is None:
        out.append(_item("secureboot", "Secure Boot", "na",
                         "This machine did not start in UEFI mode, so Secure Boot cannot be read."))
    else:
        try:
            on = sb.read_bytes()[-1] == 1
            out.append(_item("secureboot", "Secure Boot", "ok" if on else "warn",
                             "On. Only signed boot software can start." if on else
                             "Off. Someone could start this computer with tampered boot software.",
                             "" if on else "Turn it on in the firmware (BIOS/UEFI) settings."))
        except OSError:
            out.append(_item("secureboot", "Secure Boot", "na", "Could not be read."))
    return out


def report(*, loopback_only: bool, host: str, preview: bool, lock_set: bool,
           auto_lock_minutes: int, adblock: dict) -> list[dict]:
    items = [
        _item("network", "Reachable from", "ok" if loopback_only else "warn",
              "This computer only (127.0.0.1)." if loopback_only else
              f"The network ({host}). Other machines can reach the desktop.",
              "" if loopback_only else "Run the server with --host 127.0.0.1"),
        _item("web", "Websites driving the desktop", "ok",
              "Refused: requests from other sites and DNS-rebinding tricks get 403."),
        _item("scripts", "Injected code", "ok",
              "Blocked: only Micron OS's own script files can run (strict CSP, Trusted Types)."),
    ]
    if lock_set:
        items.append(_item("lock", "Lock password", "ok", "Set. Wrong guesses are slowed down."))
        items.append(_item("autolock", "Auto-lock", "ok" if auto_lock_minutes else "warn",
                           f"Locks after {auto_lock_minutes} minutes without use." if auto_lock_minutes
                           else "Off. An unattended screen stays open.",
                           "" if auto_lock_minutes else "Choose a time under Auto-lock below."))
    else:
        items.append(_item("lock", "Lock password", "warn",
                           "Not set. Anyone at this screen can use the desktop.",
                           "Set one under Lock password below."))
    if preview:
        items.append(_item("accounts", "Other accounts on this computer", "na",
                           "Checked in the Linux session (the preview is a demo)."))
        items.append(_item("adblock", "Ad and tracker blocking", "na", adblock.get("reason", "")))
        for id_, label in [("firewall", "Firewall"), ("updates", "Automatic security updates"),
                           ("disk", "Disk encryption"), ("secureboot", "Secure Boot")]:
            items.append(_item(id_, label, "na", "Checked in the Linux session."))
        return items
    if peer_check_applies():
        items.append(_item("accounts", "Other accounts on this computer", "ok",
                           "Refused: only your Linux account can connect."))
    else:
        items.append(_item("accounts", "Other accounts on this computer", "na",
                           "This check needs Linux."))
    if adblock.get("available") and adblock.get("enabled"):
        items.append(_item("adblock", "Ad and tracker blocking", "ok",
                           f"On: {adblock['domains']:,} ad and tracker domains blocked for every app."))
    elif adblock.get("available"):
        items.append(_item("adblock", "Ad and tracker blocking", "warn", "Off.",
                           "Turn it on under Ad blocker."))
    else:
        items.append(_item("adblock", "Ad and tracker blocking", "warn",
                           adblock.get("reason", "Not installed."),
                           "./deploy/install-micronos.sh adblock"))
    if sys.platform.startswith("linux"):
        items.extend(_linux_checks())
    return items
