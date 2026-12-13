"""Micron OS system services: settings, the app registry, native Linux
controls, and saved Projects. No assistant involved.

Honesty rule for everything here: a control the current environment cannot
really perform reports itself as unavailable, with the reason. Nothing
returns success for an operation that did not happen. The browser preview
(PREVIEW = True) never touches the host machine's sound, power or programs.
"""

from __future__ import annotations

import json
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

PREVIEW = os.environ.get("MICRON_PREVIEW") == "1"
APPS_DIR = Path(os.environ.get("MICRON_APPS_DIR") or Path(__file__).parent / "apps").resolve()
STARTED = time.time()


def state_dir() -> Path:
    return Path(os.environ.get("MICRON_STATE_DIR") or Path.home() / ".micron")


def _write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(tmp, path)          # atomic: a crash never leaves half a file


def _read_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def is_linux_session() -> bool:
    return sys.platform.startswith("linux") and not PREVIEW


def native_reason() -> str:
    if PREVIEW:
        return "Needs the Linux session — this is the browser preview."
    return "Needs the Linux session — this machine is not running Linux."


# ---- first boot -----------------------------------------------------------------
# On a real Micron OS machine nothing opens until the owner has created a
# password. MICRON_FIRST_BOOT=off turns the gate off (the browser preview
# does, unless asked to show it with MICRON_FIRST_BOOT=require).

def first_boot_gate() -> bool:
    mode = os.environ.get("MICRON_FIRST_BOOT", "off" if PREVIEW else "require")
    return mode != "off"


def _setup_file() -> Path:
    return state_dir() / "setup.json"


def setup_done() -> bool:
    return _setup_file().exists()


def mark_setup_done() -> None:
    path = _setup_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump({"completed": int(time.time()), "version": 1}, f)
    os.replace(tmp, path)


# ---- settings ---------------------------------------------------------------

APP_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
SETTINGS = {
    # key: (validator, default)
    "theme": (lambda v: v in {"graphite", "paper"}, "graphite"),
    "accent": (lambda v: v in {"brass", "steel", "copper", "sage"}, "brass"),
    "text_size": (lambda v: v in {90, 100, 110, 125}, 100),
    "reduce_motion": (lambda v: isinstance(v, bool), False),
    "clock_24h": (lambda v: isinstance(v, bool), False),
    "welcomed": (lambda v: isinstance(v, bool), False),
    # minutes without use before the lock comes down (0 = never); only
    # matters when a lock password is set
    "auto_lock_minutes": (lambda v: type(v) is int and v in {0, 1, 5, 10, 15, 30, 60}, 10),
    "pinned": (lambda v: isinstance(v, list) and len(v) <= 30
               and all(isinstance(x, str) and APP_ID.match(x) for x in v),
               ["files", "chrome", "editor", "settings"]),
}


def _settings_file() -> Path:
    return state_dir() / "settings.json"


def load_settings() -> dict:
    saved = _read_json(_settings_file(), {})
    out = {}
    for key, (ok, default) in SETTINGS.items():
        v = saved.get(key, default) if isinstance(saved, dict) else default
        out[key] = v if ok(v) else default
    return out


def update_settings(patch: dict) -> dict:
    if not isinstance(patch, dict) or not patch:
        raise ValueError("send at least one setting")
    current = load_settings()
    for key, value in patch.items():
        if key not in SETTINGS:
            raise ValueError(f"unknown setting: {key}")
        ok, _ = SETTINGS[key]
        if not ok(value):
            raise ValueError(f"invalid value for {key}")
        current[key] = value
    _write_json(_settings_file(), current)
    return current


# ---- apps ---------------------------------------------------------------------
# An app is a folder with app.json. "system" apps are part of the OS and
# cannot be uninstalled; every other app is preinstalled-but-removable.
# Uninstall MOVES the folder to ~/.micron/uninstalled, so it can be put back.

def _manifest(d: Path) -> dict | None:
    m = d / "app.json"
    if not (d.is_dir() and m.exists() and APP_ID.match(d.name)):
        return None
    try:
        meta = json.loads(m.read_text(encoding="utf-8"))
    except ValueError:
        return None
    meta["id"] = d.name
    meta["icon_url"] = f"/apps/{d.name}/icon.svg" if (d / "icon.svg").exists() else None
    meta["system"] = bool(meta.get("system"))
    meta["removable"] = not meta["system"]
    native = meta.get("native")
    meta["kind"] = "native" if native else "window"
    if native:
        exe = find_native(meta)
        meta["available"] = bool(exe) and is_linux_session()
        if not is_linux_session():
            meta["unavailable_reason"] = native_reason()
        elif not exe:
            meta["unavailable_reason"] = (f"{meta.get('name', d.name)} is not installed. "
                                          + (native.get("install_hint") or ""))
    return meta


def find_native(meta: dict) -> str | None:
    for cand in (meta.get("native") or {}).get("exec", []):
        if isinstance(cand, str):
            hit = shutil.which(cand)
            if hit:
                return hit
    return None


def list_apps() -> list[dict]:
    apps = []
    if APPS_DIR.is_dir():
        for d in sorted(APPS_DIR.iterdir()):
            meta = _manifest(d)
            if meta:
                apps.append(meta)
    return apps


def get_app(app_id: str) -> dict | None:
    if not isinstance(app_id, str) or not APP_ID.match(app_id):
        return None
    return _manifest(APPS_DIR / app_id)


def launch_native(app_id: str) -> dict:
    meta = get_app(app_id)
    if not meta or meta["kind"] != "native":
        raise FileNotFoundError("no such native app")
    if not is_linux_session():
        raise PermissionError(native_reason())
    exe = find_native(meta)
    if not exe:
        raise FileNotFoundError(meta.get("unavailable_reason") or "not installed")
    args = [exe] + [a for a in meta["native"].get("args", []) if isinstance(a, str)]
    _spawn_in_session(args)
    return {"launched": meta["name"], "exec": exe}


def _spawn_in_session(args: list[str]) -> None:
    """Start a program as part of the owner's own desktop session.

    The Micron OS server runs locked down (NoNewPrivileges, read-only system;
    see deploy/micronos.service). Its children would inherit that: sudo in a
    Terminal opened from the menu would refuse to work. systemd-run --user
    asks the owner's own session manager to start the program instead, so it
    runs exactly as if the owner had started it, with the session's display.
    Without systemd (or outside the service) it starts directly."""
    env = dict(os.environ)
    env.setdefault("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
    run = shutil.which("systemd-run")
    if run and Path(env["XDG_RUNTIME_DIR"], "systemd").exists():
        cmd = [run, "--user", "--collect", "--quiet", "--no-block", "--", *args]
        r = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=15)
        if r.returncode != 0:
            raise OSError((r.stderr or "systemd-run failed").strip()[:300])
        return
    subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)


def open_with_system(path: Path) -> dict:
    """Hand a file to the Linux session's default app (xdg-open). In the
    preview this refuses instead of opening anything on the host."""
    if not is_linux_session():
        raise PermissionError(native_reason())
    exe = shutil.which("xdg-open")
    if not exe:
        raise FileNotFoundError("xdg-open not found; install xdg-utils")
    if not path.is_file():
        raise FileNotFoundError(path.name)
    _spawn_in_session([exe, str(path)])
    return {"opened": path.name}


def _uninstalled_dir() -> Path:
    return state_dir() / "uninstalled"


def uninstall_app(app_id: str) -> dict:
    meta = get_app(app_id)
    if not meta:
        raise FileNotFoundError("no such app")
    if meta["system"]:
        raise PermissionError(f"{meta['name']} is part of Micron OS and cannot be uninstalled")
    dest = _uninstalled_dir() / app_id
    if dest.exists():
        shutil.rmtree(dest)            # an older uninstalled copy of the same app
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(APPS_DIR / app_id), str(dest))
    s = load_settings()
    if app_id in s["pinned"]:
        update_settings({"pinned": [p for p in s["pinned"] if p != app_id]})
    return {"uninstalled": meta["name"]}


def list_uninstalled() -> list[dict]:
    out = []
    d = _uninstalled_dir()
    if d.is_dir():
        for sub in sorted(d.iterdir()):
            meta = _read_json(sub / "app.json", None)
            if isinstance(meta, dict) and APP_ID.match(sub.name):
                out.append({"id": sub.name, "name": meta.get("name", sub.name),
                            "icon": meta.get("icon", "")})
    return out


def restore_app(app_id: str) -> dict:
    if not isinstance(app_id, str) or not APP_ID.match(app_id):
        raise ValueError("bad app id")
    src = _uninstalled_dir() / app_id
    if not (src / "app.json").exists():
        raise FileNotFoundError("that app is not in the uninstalled list")
    if (APPS_DIR / app_id).exists():
        raise FileExistsError("an app with that id is already installed")
    shutil.move(str(src), str(APPS_DIR / app_id))
    return {"restored": app_id}


# ---- native controls: sound, power ----------------------------------------------

def _run(args: list[str], timeout: float = 4) -> str:
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout,
                          check=True).stdout


def sound_state() -> dict:
    if not is_linux_session():
        return {"available": False, "reason": native_reason()}
    try:
        if shutil.which("wpctl"):
            out = _run(["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"])
            m = re.search(r"Volume:\s*([\d.]+)", out)
            return {"available": True, "backend": "wpctl",
                    "volume": round(float(m.group(1)) * 100) if m else None,
                    "muted": "MUTED" in out}
        if shutil.which("pactl"):
            out = _run(["pactl", "get-sink-volume", "@DEFAULT_SINK@"])
            m = re.search(r"(\d+)%", out)
            mute = _run(["pactl", "get-sink-mute", "@DEFAULT_SINK@"])
            return {"available": True, "backend": "pactl",
                    "volume": int(m.group(1)) if m else None, "muted": "yes" in mute}
    except (subprocess.SubprocessError, OSError, ValueError) as exc:
        return {"available": False, "reason": f"The sound service did not answer: {exc}"}
    return {"available": False,
            "reason": "No PipeWire (wpctl) or PulseAudio (pactl) found on this machine."}


def set_volume(volume) -> dict:
    if not isinstance(volume, (int, float)) or not 0 <= volume <= 100:
        raise ValueError("volume must be 0-100")
    st = sound_state()
    if not st.get("available"):
        raise PermissionError(st.get("reason") or "sound unavailable")
    if st["backend"] == "wpctl":
        _run(["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", f"{volume / 100:.2f}"])
    else:
        _run(["pactl", "set-sink-volume", "@DEFAULT_SINK@", f"{int(volume)}%"])
    return sound_state()          # report what the system now says, not what we asked


def power_state() -> dict:
    if not is_linux_session():
        return {"available": False, "reason": native_reason()}
    if not shutil.which("systemctl"):
        return {"available": False, "reason": "systemctl not found."}
    return {"available": True,
            "note": "Restart and shut down go through logind; the core install "
                    "role adds the polkit rule that allows them."}


def _uptime() -> int | None:
    try:
        return int(float(Path("/proc/uptime").read_text().split()[0]))
    except (OSError, ValueError, IndexError):
        return None


def system_info() -> dict:
    return {
        "os": "Micron OS",
        "mode": "preview" if PREVIEW else ("linux" if sys.platform.startswith("linux") else "other"),
        "host_platform": f"{platform.system()} {platform.release()}",
        "hostname": socket.gethostname(),
        "uptime_s": _uptime() if is_linux_session() else None,
        "server_uptime_s": int(time.time() - STARTED),
        "sound": sound_state(),
        "power": power_state(),
    }


# ---- Projects: a folder plus the window layout around it ----------------------

STATES = {"normal", "maximized", "left", "right", "minimized"}


def _projects_file() -> Path:
    return state_dir() / "projects.json"


def list_projects() -> list[dict]:
    data = _read_json(_projects_file(), [])
    return data if isinstance(data, list) else []


def _clean_window(w) -> dict:
    if not isinstance(w, dict) or not isinstance(w.get("app"), str) or not APP_ID.match(w["app"]):
        raise ValueError("each window needs an app id")
    params = w.get("params") or {}
    if not isinstance(params, dict) or not all(
            isinstance(k, str) and isinstance(v, str) and len(v) < 1000 for k, v in params.items()):
        raise ValueError("window params must be short strings")
    geom = w.get("geom") or {}
    clean_geom = {k: int(geom[k]) for k in ("x", "y", "w", "h")
                  if isinstance(geom.get(k), (int, float))}
    state = w.get("state", "normal")
    if state not in STATES:
        raise ValueError("bad window state")
    return {"app": w["app"], "params": params, "geom": clean_geom, "state": state}


def save_project(p: dict) -> dict:
    if not isinstance(p, dict):
        raise ValueError("bad project")
    name = (p.get("name") or "").strip()
    if not name or len(name) > 60:
        raise ValueError("a project needs a name (up to 60 characters)")
    folder = p.get("folder") or ""
    if not isinstance(folder, str) or len(folder) > 1000:
        raise ValueError("bad folder")
    windows = p.get("windows") or []
    if not isinstance(windows, list) or len(windows) > 20:
        raise ValueError("up to 20 windows per project")
    proj = {"name": name, "folder": folder,
            "windows": [_clean_window(w) for w in windows],
            "saved": time.strftime("%Y-%m-%d %H:%M")}
    projects = [x for x in list_projects() if x.get("name") != name]
    projects.insert(0, proj)
    _write_json(_projects_file(), projects[:50])
    return proj


def delete_project(name: str) -> dict:
    projects = list_projects()
    kept = [x for x in projects if x.get("name") != name]
    if len(kept) == len(projects):
        raise FileNotFoundError("no such project")
    _write_json(_projects_file(), kept)
    return {"deleted": name}


# ---- ad blocker (the privileged half lives in micron_adblock.py) ------------------

def adblock_state() -> dict:
    import micron_adblock as ab
    if PREVIEW:
        return {"available": False, "reason": native_reason()}
    if not sys.platform.startswith("linux"):
        return {"available": False, "reason": "The ad blocker needs Linux."}
    if not os.access(ab.REQ, os.W_OK):
        return {"available": False,
                "reason": "Not installed. Install it with: ./deploy/install-micronos.sh adblock"}
    st = ab.status()
    try:
        allow = sorted(ab.parse_allow((ab.REQ / "allow.txt").read_text()[:200_000]))
    except OSError:
        allow = []
    return {"available": True, **st, "allow": allow}


def _write_user_file(path: Path, text: str) -> None:
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags, 0o644)
    with os.fdopen(fd, "w") as f:
        f.write(text)


def adblock_request(body: dict) -> dict:
    import micron_adblock as ab
    st = adblock_state()
    if not st["available"]:
        raise PermissionError(st["reason"])
    if "allow" in body:
        raw = body["allow"]
        if not isinstance(raw, list) or len(raw) > 500:
            raise ValueError("allow must be a list of up to 500 site names")
        names = ab.parse_allow("\n".join(str(x) for x in raw))
        bad = [str(x) for x in raw if str(x).strip() and str(x).strip().lower().rstrip(".") not in names]
        if bad:
            raise ValueError("not a site name: " + ", ".join(bad[:3]))
        _write_user_file(ab.REQ / "allow.txt", "\n".join(sorted(names)) + "\n")
        want = st["enabled"]
    else:
        want = bool(body.get("enabled"))
    # A systemd path unit (root) sees this file change and applies it. We do
    # not claim it worked: the shell polls the real state in /etc/hosts.
    _write_user_file(ab.REQ / "request", "on\n" if want else "off\n")
    return {"requested": "on" if want else "off", **adblock_state()}
