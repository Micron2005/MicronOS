"""Micron OS hardware controls: brightness, battery, volume steps, Wi-Fi and
Bluetooth.

Rules, same as the rest of the desktop:
- Every change reports what the system says AFTERWARDS, never what was asked.
- When something can't work here (preview, no such hardware, missing service),
  it says so and why; it never pretends.
- Nothing typed by the user reaches a shell. Commands run as argument lists;
  a Wi-Fi password goes through a private stdin pipe, never a command
  argument (other programs can read those).

Where things come from:
- Brightness and battery: the kernel's sysfs files (/sys/class/backlight,
  /sys/class/power_supply). MICRON_SYSFS points elsewhere for tests.
- Wi-Fi (and wired networking): NetworkManager, through `nmcli`.
- Bluetooth: BlueZ, through `bluetoothctl`.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import micron_system as _sys_mod


def sysfs() -> Path:
    return Path(os.environ.get("MICRON_SYSFS") or "/sys")


def _unavailable(reason: str) -> dict:
    return {"available": False, "reason": reason}


def _cmd(args: list[str], timeout: float = 10, stdin: str | None = None) -> str:
    r = subprocess.run(args, capture_output=True, text=True, timeout=timeout, input=stdin)
    if r.returncode != 0:
        msg = (r.stderr or r.stdout).strip().splitlines()
        raise RuntimeError(msg[-1] if msg else f"{args[0]} failed")
    return r.stdout


def _linux() -> str | None:
    """None when hardware controls can work here, else the reason they can't."""
    if not _sys_mod.is_linux_session():
        return _sys_mod.native_reason()
    return None


# ---- brightness ---------------------------------------------------------------

# Like systemd: prefer the firmware's control, then the platform's, then raw.
_BL_ORDER = {"firmware": 0, "platform": 1, "raw": 2}
MIN_BRIGHTNESS = 5          # percent: never let the screen go fully dark


def _backlight() -> Path | None:
    base = sysfs() / "class" / "backlight"
    try:
        devs = [d for d in base.iterdir() if (d / "max_brightness").exists()]
    except OSError:
        return None
    def rank(d: Path):
        try:
            t = (d / "type").read_text().strip()
        except OSError:
            t = "raw"
        return (_BL_ORDER.get(t, 3), d.name)
    return min(devs, key=rank) if devs else None


def brightness_state() -> dict:
    if (why := _linux()):
        return _unavailable(why)
    d = _backlight()
    if not d:
        return _unavailable("This screen has no adjustable brightness here "
                            "(a desktop monitor sets its own, with its buttons).")
    try:
        cur = int((d / "brightness").read_text())
        top = int((d / "max_brightness").read_text())
    except (OSError, ValueError) as exc:
        return _unavailable(f"Could not read the brightness: {exc}")
    return {"available": True, "device": d.name,
            "percent": round(cur * 100 / top) if top else 0,
            "writable": os.access(d / "brightness", os.W_OK)}


def set_brightness(percent) -> dict:
    if isinstance(percent, bool) or not isinstance(percent, (int, float)) or not 0 <= percent <= 100:
        raise ValueError("brightness must be 0-100")
    st = brightness_state()
    if not st.get("available"):
        raise PermissionError(st["reason"])
    d = _backlight()
    top = int((d / "max_brightness").read_text())
    pct = max(MIN_BRIGHTNESS, float(percent))
    value = max(1, round(top * pct / 100))
    try:
        (d / "brightness").write_text(str(value))
    except PermissionError:
        raise PermissionError("Micron OS is not allowed to change the brightness "
                              "(the system's brightness rule is missing).") from None
    except OSError as exc:
        raise PermissionError(f"The screen refused the brightness change: {exc.strerror}") from None
    return brightness_state()


def step_brightness(delta) -> dict:
    if isinstance(delta, bool) or not isinstance(delta, (int, float)) or not -100 <= delta <= 100:
        raise ValueError("step must be -100 to 100")
    st = brightness_state()
    if not st.get("available"):
        raise PermissionError(st["reason"])
    return set_brightness(min(100, max(0, st["percent"] + delta)))


# ---- battery --------------------------------------------------------------------

def battery_state() -> dict:
    if (why := _linux()):
        return _unavailable(why)
    base = sysfs() / "class" / "power_supply"
    bats, plugged = [], None
    try:
        supplies = sorted(base.iterdir())
    except OSError:
        supplies = []
    for d in supplies:
        def read(name):
            try:
                return (d / name).read_text().strip()
            except OSError:
                return None
        kind = read("type")
        if kind == "Mains":
            plugged = (plugged or False) or read("online") == "1"
        elif kind == "Battery" and read("scope") != "Device":   # not a mouse's battery
            try:
                cap = int(read("capacity"))
            except (TypeError, ValueError):
                continue
            bats.append((cap, read("status") or "Unknown"))
    if not bats:
        return _unavailable("No battery: this computer runs on mains power.")
    cap = round(sum(c for c, _ in bats) / len(bats))
    status = bats[0][1]
    return {"available": True, "percent": cap, "status": status,
            "charging": status == "Charging",
            "plugged": plugged if plugged is not None else status in ("Charging", "Full", "Not charging")}


# ---- volume steps (the slider itself lives in micron_system) ------------------

def step_volume(delta) -> dict:
    if isinstance(delta, bool) or not isinstance(delta, (int, float)) or not -100 <= delta <= 100:
        raise ValueError("step must be -100 to 100")
    st = _sys_mod.sound_state()
    if not st.get("available"):
        raise PermissionError(st.get("reason") or "sound unavailable")
    return _sys_mod.set_volume(min(100, max(0, (st.get("volume") or 0) + delta)))


def toggle_mute() -> dict:
    st = _sys_mod.sound_state()
    if not st.get("available"):
        raise PermissionError(st.get("reason") or "sound unavailable")
    if st["backend"] == "wpctl":
        _cmd(["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "toggle"])
    else:
        _cmd(["pactl", "set-sink-mute", "@DEFAULT_SINK@", "toggle"])
    return _sys_mod.sound_state()


# ---- Wi-Fi (NetworkManager) -------------------------------------------------------

def _nm() -> str | None:
    if (why := _linux()):
        return why
    if not shutil.which("nmcli"):
        return "The network service (NetworkManager) is not installed."
    return None


def _terse(line: str) -> list[str]:
    """Split one line of `nmcli -t` output: fields are ':'-separated, and a
    ':' or '\\' inside a field is escaped with '\\'."""
    out, cur, esc = [], [], False
    for ch in line:
        if esc:
            cur.append(ch); esc = False
        elif ch == "\\":
            esc = True
        elif ch == ":":
            out.append("".join(cur)); cur = []
        else:
            cur.append(ch)
    out.append("".join(cur))
    return out


def _wifi_device() -> tuple[str | None, str | None, str | None]:
    """(device, state, connection) of the first Wi-Fi device."""
    for line in _cmd(["nmcli", "-t", "-f", "DEVICE,TYPE,STATE,CONNECTION", "device"]).splitlines():
        f = _terse(line)
        if len(f) >= 4 and f[1] == "wifi":
            return f[0], f[2], (f[3] or None)
    return None, None, None


def wifi_state() -> dict:
    if (why := _nm()):
        return _unavailable(why)
    try:
        radio = _cmd(["nmcli", "-t", "-f", "WIFI", "general"]).strip()
        dev, state, conn = _wifi_device()
    except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
        return _unavailable(f"The network service did not answer: {exc}")
    if not dev:
        return _unavailable("No Wi-Fi adapter was found (or its driver is missing).")
    return {"available": True, "enabled": radio == "enabled", "device": dev,
            "connected": state == "connected", "network": conn if state == "connected" else None}


def _known_wifi() -> set[str]:
    names = set()
    for line in _cmd(["nmcli", "-t", "-f", "NAME,TYPE", "connection", "show"]).splitlines():
        f = _terse(line)
        if len(f) >= 2 and f[1] in ("802-11-wireless", "wifi"):
            names.add(f[0])
    return names


def wifi_networks(rescan: bool = True) -> dict:
    st = wifi_state()
    if not st.get("available"):
        return dict(st, networks=[])
    if not st["enabled"]:
        return dict(st, networks=[])
    out = _cmd(["nmcli", "-t", "-f", "IN-USE,SSID,SIGNAL,SECURITY", "device", "wifi", "list",
                "--rescan", "yes" if rescan else "no"], timeout=25)
    known, best = _known_wifi(), {}
    for line in out.splitlines():
        f = _terse(line)
        if len(f) < 4 or not f[1]:
            continue                       # hidden networks have no name to show
        ssid = f[1]
        try:
            signal = int(f[2])
        except ValueError:
            signal = 0
        net = {"ssid": ssid, "signal": signal,
               "secure": f[3] not in ("", "--"), "security": f[3] if f[3] != "--" else "",
               "active": f[0] == "*", "known": ssid in known}
        if ssid not in best or net["active"] or signal > best[ssid]["signal"]:
            best[ssid] = net
    nets = sorted(best.values(), key=lambda n: (not n["active"], not n["known"], -n["signal"]))
    return dict(st, networks=nets)


_SSID_BAD = re.compile(r"[\x00-\x1f\x7f]")


def _check_ssid(ssid) -> str:
    if not isinstance(ssid, str) or not ssid or len(ssid.encode()) > 32 or _SSID_BAD.search(ssid):
        raise ValueError("not a valid network name")
    return ssid


def set_wifi_enabled(on) -> dict:
    if not isinstance(on, bool):
        raise ValueError("on must be true or false")
    if (why := _nm()):
        raise PermissionError(why)
    _cmd(["nmcli", "radio", "wifi", "on" if on else "off"])
    return wifi_state()


def wifi_connect(ssid, password=None) -> dict:
    ssid = _check_ssid(ssid)
    if password is not None:
        if not isinstance(password, str) or _SSID_BAD.search(password):
            raise ValueError("not a valid password")
        if not (8 <= len(password) <= 63 or re.fullmatch(r"[0-9a-fA-F]{64}", password)):
            raise ValueError("Wi-Fi passwords are 8 to 63 characters")
    if (why := _nm()):
        raise PermissionError(why)
    if ssid in _known_wifi() and password is None:
        _cmd(["nmcli", "--wait", "30", "connection", "up", "id", ssid], timeout=40)
        return wifi_state()
    dev, _, _ = _wifi_device()
    if not dev:
        raise PermissionError("No Wi-Fi adapter was found.")
    created = False
    if ssid in _known_wifi():
        # A new password for a known network: replace the saved one.
        _cmd(["nmcli", "connection", "delete", "id", ssid])
    args = ["nmcli", "connection", "add", "type", "wifi", "con-name", ssid,
            "ifname", dev, "ssid", ssid]
    if password is not None:
        args += ["wifi-sec.key-mgmt", "wpa-psk"]
    _cmd(args); created = True
    try:
        # The password travels on stdin ("passwd-file" read from /dev/stdin),
        # so it never appears in any program's command line.
        secret = f"802-11-wireless-security.psk:{password}\n" if password is not None else None
        up = ["nmcli", "--wait", "30", "connection", "up", "id", ssid]
        if secret:
            up += ["passwd-file", "/dev/stdin"]
        _cmd(up, timeout=40, stdin=secret)
    except Exception as exc:
        if created:   # a wrong password must not leave a broken saved network
            try:
                _cmd(["nmcli", "connection", "delete", "id", ssid])
            except Exception:
                pass
        why = str(exc)
        if "Secrets were required" in why or "802-1x" in why:
            raise PermissionError(f"Wrong password for {ssid}.") from None
        if "No network with SSID" in why:
            raise PermissionError(f"{ssid} is out of range.") from None
        raise PermissionError(f"Could not connect to {ssid}: {why}") from None
    return wifi_state()


def wifi_disconnect() -> dict:
    if (why := _nm()):
        raise PermissionError(why)
    dev, state, _ = _wifi_device()
    if dev and state == "connected":
        _cmd(["nmcli", "device", "disconnect", dev])
    return wifi_state()


def wifi_forget(ssid) -> dict:
    ssid = _check_ssid(ssid)
    if (why := _nm()):
        raise PermissionError(why)
    if ssid not in _known_wifi():
        raise FileNotFoundError("that network is not saved")
    _cmd(["nmcli", "connection", "delete", "id", ssid])
    return wifi_state()


# ---- Bluetooth (BlueZ) ----------------------------------------------------------------

_ADDR = re.compile(r"^[0-9A-F]{2}(:[0-9A-F]{2}){5}$")


def _bt() -> str | None:
    if (why := _linux()):
        return why
    if not shutil.which("bluetoothctl"):
        return "The Bluetooth service (BlueZ) is not installed."
    return None


def _check_addr(addr) -> str:
    if not isinstance(addr, str) or not _ADDR.match(addr.upper()):
        raise ValueError("not a valid Bluetooth address")
    return addr.upper()


def _bt_devices(which: str | None = None) -> dict[str, str]:
    args = ["bluetoothctl", "devices"] + ([which] if which else [])
    out = {}
    for line in _cmd(args).splitlines():
        m = re.match(r"^Device\s+([0-9A-F:]{17})\s*(.*)$", line.strip(), re.I)
        if m:
            out[m[1].upper()] = m[2].strip() or m[1].upper()
    return out


def bluetooth_state() -> dict:
    if (why := _bt()):
        return _unavailable(why)
    try:
        show = _cmd(["bluetoothctl", "show"])
    except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
        return _unavailable(f"No Bluetooth adapter was found ({exc}).")
    if "Controller" not in show:
        return _unavailable("No Bluetooth adapter was found (or its driver is missing).")
    return {"available": True, "powered": bool(re.search(r"Powered:\s*yes", show))}


def bluetooth_devices(scan: bool = False) -> dict:
    st = bluetooth_state()
    if not st.get("available") or not st["powered"]:
        return dict(st, devices=[])
    if scan:
        try:
            _cmd(["bluetoothctl", "--timeout", "8", "scan", "on"], timeout=15)
        except RuntimeError:
            pass        # scan ends with a timeout message on some versions
    every, paired, connected = _bt_devices(), _bt_devices("Paired"), _bt_devices("Connected")
    devs = [{"address": a, "name": n, "paired": a in paired, "connected": a in connected}
            for a, n in every.items()]
    devs.sort(key=lambda d: (not d["connected"], not d["paired"], d["name"].lower()))
    return dict(st, devices=devs)


def set_bluetooth_powered(on) -> dict:
    if not isinstance(on, bool):
        raise ValueError("on must be true or false")
    if (why := _bt()):
        raise PermissionError(why)
    _cmd(["bluetoothctl", "power", "on" if on else "off"])
    return bluetooth_state()


def bluetooth_action(action, addr) -> dict:
    addr = _check_addr(addr)
    if (why := _bt()):
        raise PermissionError(why)
    steps = {"pair": [["pair"], ["trust"], ["connect"]], "connect": [["connect"]],
             "disconnect": [["disconnect"]], "forget": [["remove"]]}.get(action)
    if steps is None:
        raise ValueError("unknown Bluetooth action")
    for s in steps:
        try:
            _cmd(["bluetoothctl"] + s + [addr], timeout=30)
        except RuntimeError as exc:
            raise PermissionError(f"Bluetooth {s[0]} failed: {exc}") from None
    return bluetooth_devices()


# ---- one call for the taskbar -----------------------------------------------------

def overview() -> dict:
    return {"brightness": brightness_state(), "battery": battery_state(),
            "sound": _sys_mod.sound_state(), "wifi": wifi_state(),
            "bluetooth": bluetooth_state()}
