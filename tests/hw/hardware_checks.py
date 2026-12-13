"""Micron OS: first-boot setup and hardware controls, on real Linux.

Runs inside a throwaway container with no network. The real server runs as
a normal user; stand-in programs play NetworkManager (nmcli), BlueZ
(bluetoothctl) and PipeWire (wpctl), and a fake /sys plays the screen
backlight and the battery. Usage:  python3 -I hardware_checks.py /src /t
"""
import json, os, shutil, socket, stat, subprocess, sys, time
import urllib.request, urllib.error
from pathlib import Path

SRC, T = Path(sys.argv[1]), Path(sys.argv[2])
W = Path("/tmp/hw"); shutil.rmtree(W, ignore_errors=True); W.mkdir()
APP = W / "app"; shutil.copytree(SRC, APP, ignore=shutil.ignore_patterns(".git", ".preview", "__pycache__"))
BIN = W / "bin"; shutil.copytree(T / "fakebin", BIN)
for f in BIN.iterdir():
    f.chmod(0o755)
STATE = W / "fake"; STATE.mkdir()
SYS = W / "sys"
HOME = W / "home"; HOME.mkdir()

passed = failed = 0
def check(name, ok, info=""):
    global passed, failed
    passed += bool(ok); failed += (not ok)
    print(("PASS " if ok else "FAIL ") + name + (f"  [{str(info)[:300]}]" if info and not ok else ""), flush=True)

def make_sys():
    shutil.rmtree(SYS, ignore_errors=True)
    bl = SYS / "class/backlight/amdgpu_bl1"; bl.mkdir(parents=True)
    (bl / "max_brightness").write_text("255\n"); (bl / "brightness").write_text("128\n"); (bl / "type").write_text("raw\n")
    fw = SYS / "class/backlight/acpi_video0"; fw.mkdir(parents=True)     # firmware: preferred
    (fw / "max_brightness").write_text("100\n"); (fw / "brightness").write_text("50\n"); (fw / "type").write_text("firmware\n")
    bat = SYS / "class/power_supply/BAT0"; bat.mkdir(parents=True)
    for k, v in {"type": "Battery", "capacity": "82", "status": "Discharging"}.items(): (bat / k).write_text(v + "\n")
    mouse = SYS / "class/power_supply/hidpp_battery_0"; mouse.mkdir(parents=True)
    for k, v in {"type": "Battery", "capacity": "5", "status": "Discharging", "scope": "Device"}.items(): (mouse / k).write_text(v + "\n")
    ac = SYS / "class/power_supply/AC"; ac.mkdir(parents=True)
    (ac / "type").write_text("Mains\n"); (ac / "online").write_text("0\n")

PORT = 8711
SRV = None
def start(**extra):
    global SRV
    env = {"PATH": f"{BIN}:/usr/bin:/bin", "HOME": str(HOME), "MICRON_STATE_DIR": str(HOME / ".micron"),
           "MICRON_ASSISTANT_MODULE": "", "MICRON_SYSFS": str(SYS), "FAKE_HW": str(STATE), "LANG": "C.UTF-8"}
    env.update(extra)
    SRV = subprocess.Popen([sys.executable, "-E", "-s", str(APP / "run_server.py"), "--host", "127.0.0.1", "--port", str(PORT)],
                           cwd=APP, env=env, stdout=open(W / "server.log", "a"), stderr=subprocess.STDOUT)
    for _ in range(80):
        try:
            socket.create_connection(("127.0.0.1", PORT), 0.3).close(); return
        except OSError:
            time.sleep(0.25)
    raise SystemExit("server did not start:\n" + (W / "server.log").read_text()[-2000:])
def stop():
    SRV.terminate(); SRV.wait(10)

COOKIE = None
def req(path, body=None, cookie=True, headers=None):
    h = {"Content-Type": "application/json"} if body is not None else {}
    if cookie and COOKIE: h["Cookie"] = "mos_session=" + COOKIE
    h.update(headers or {})
    r = urllib.request.Request(f"http://127.0.0.1:{PORT}{path}", method="POST" if body is not None else "GET",
                               data=json.dumps(body).encode() if body is not None else None, headers=h)
    try:
        with urllib.request.urlopen(r, timeout=60) as resp:
            raw, code, hdrs = resp.read(), resp.status, resp.headers
    except urllib.error.HTTPError as e:
        raw, code, hdrs = e.read(), e.code, e.headers
    try:
        data = json.loads(raw or b"{}")
    except ValueError:
        data = {"_text": raw.decode("utf-8", "replace")}
    return code, data, hdrs

def cookie_of(hdrs):
    sc = hdrs.get("Set-Cookie") or ""
    return sc.split("mos_session=", 1)[1].split(";", 1)[0] if "mos_session=" in sc else None

make_sys()
PW = "a long first password"

# =============================================================================
print("== 1. first boot: nothing opens until a password exists")
start()
c, d, _ = req("/")
check("the first screen is the 'create your password' page", c == 200 and "Welcome to Micron OS" in d.get("_text", ""), (c, str(d)[:120]))
c, d, _ = req("/api/session")
check("the session says setup is needed and a password is required", d.get("setup") is True and d.get("required") is True, d)
for path in ["/api/files/list?path=", "/api/settings", "/api/hardware", "/apps/settings/", "/shell/desktop.js"]:
    c, d, _ = req(path)
    check(f"before setup, GET {path} is refused", c == 403 and d.get("error") == "setup", (c, d))
c, d, _ = req("/api/settings", {"theme": "paper"})
check("before setup, changing settings is refused", c == 403, (c, d))
c, d, _ = req("/api/login", {"password": "anything"})
check("before setup, login is refused (there is nothing to log in to)", c == 403, (c, d))
c, d, _ = req("/shell/setup.js")
check("the setup page's own script loads", c == 200, c)
c, d, _ = req("/api/setup", {"password": PW, "confirm": PW + "x"})
check("passwords that don't match are refused", c == 400 and "match" in d.get("error", ""), (c, d))
c, d, _ = req("/api/setup", {"password": "short", "confirm": "short"})
check("a password under 8 characters is refused", c == 400, (c, d))
c, d, _ = req("/api/setup", {"password": PW, "confirm": PW, "auto_lock_minutes": 5},
              headers={"Origin": "http://evil.example"})
check("another website cannot do the setup", c == 403, (c, d))
c, d, h = req("/api/setup", {"password": PW, "confirm": PW, "auto_lock_minutes": 5})
COOKIE = cookie_of(h)
check("setup with a good password works and signs you in", c == 200 and COOKIE, (c, d))
c, d, _ = req("/api/setup", {"password": "someone else's", "confirm": "someone else's"})
check("setup works only once (no one can redo it to take over)", c == 409, (c, d))
sf = HOME / ".micron/setup.json"
check("setup is remembered, readable only by you (0600)", sf.exists() and stat.S_IMODE(sf.stat().st_mode) == 0o600,
      oct(sf.stat().st_mode) if sf.exists() else "missing")
c, d, _ = req("/api/settings")
check("signed in after setup: the desktop works", c == 200 and d.get("auto_lock_minutes") == 5, (c, d))
c, d, _ = req("/api/settings", cookie=False)
check("without the sign-in, the desktop stays locked", c == 401, (c, d))
c, d, _ = req("/api/setlock", {"password": "", "current": PW})
check("the password can't be removed on a real install", c == 409, (c, d))
c, d, h = req("/api/setlock", {"password": PW + "2", "current": PW})
check("...but it can be changed with the current one", c == 200, (c, d))
COOKIE = cookie_of(h) or COOKIE; PW = PW + "2"
stop()
start()
c, d, _ = req("/api/session", cookie=False)
check("after a restart it asks for the password, not setup again", d.get("setup") is False and d.get("locked") is True, d)
c, d, h = req("/api/login", {"password": PW}, cookie=False)
COOKIE = cookie_of(h)
check("the password works after a restart", c == 200 and COOKIE, (c, d))
stop()
sf.unlink()
start()
c, d, _ = req("/api/session", cookie=False)
check("an older install that already has a password is not sent back to setup",
      d.get("setup") is False and sf.exists(), d)
stop()
alt = HOME / ".micron-alt"
start(MICRON_STATE_DIR=str(alt), MICRON_FIRST_BOOT="off")
c, d, _ = req("/api/settings", cookie=False)
check("MICRON_FIRST_BOOT=off (developers) skips setup", c == 200, (c, d))
stop()

# =============================================================================
print("\n== 2. brightness (fake backlight: firmware 0-100 and raw 0-255)")
start()
c, d, h = req("/api/login", {"password": PW}, cookie=False); COOKIE = cookie_of(h)
c, d, _ = req("/api/hardware")
b = d.get("brightness", {})
check("reads brightness from the firmware control first", b.get("device") == "acpi_video0" and b.get("percent") == 50, b)
c, d, _ = req("/api/system/brightness", {"percent": 30})
raw = (SYS / "class/backlight/acpi_video0/brightness").read_text().strip()
check("setting 30% writes 30 and reports what the system now says", c == 200 and d.get("percent") == 30 and raw == "30", (c, d, raw))
c, d, _ = req("/api/system/brightness", {"percent": 0})
check("0% is held at 5%: the screen never goes fully dark", d.get("percent") == 5, d)
c, d, _ = req("/api/system/brightness/step", {"delta": 10})
check("brightness key up: +10%", d.get("percent") == 15, d)
for bad in [150, -1, "50", True, None]:
    c, d, _ = req("/api/system/brightness", {"percent": bad})
    check(f"brightness {bad!r} is refused", c == 400, (c, d))
shutil.rmtree(SYS / "class/backlight/acpi_video0")
c, d, _ = req("/api/system/brightness", {"percent": 100})
raw = (SYS / "class/backlight/amdgpu_bl1/brightness").read_text().strip()
check("falls back to the GPU's own control (0-255 scale)", d.get("percent") == 100 and raw == "255", (d, raw))
(SYS / "class/backlight/amdgpu_bl1/brightness").chmod(0o444)
c, d, _ = req("/api/system/brightness", {"percent": 40})
check("no permission: says so honestly, changes nothing",
      c == 409 and "not allowed" in d.get("error", "") and
      (SYS / "class/backlight/amdgpu_bl1/brightness").read_text().strip() == "255", (c, d))
c, d, _ = req("/api/hardware")
check("...and reports it can read but not change it", d["brightness"].get("writable") is False, d["brightness"])
shutil.rmtree(SYS / "class/backlight")
c, d, _ = req("/api/hardware")
check("a desktop monitor (no backlight): explains its own buttons",
      d["brightness"].get("available") is False and "monitor" in d["brightness"].get("reason", ""), d["brightness"])

# =============================================================================
print("\n== 3. battery")
c, d, _ = req("/api/hardware"); bt = d.get("battery", {})
check("reads the laptop battery: 82%, discharging, unplugged",
      bt.get("percent") == 82 and bt.get("status") == "Discharging" and bt.get("plugged") is False, bt)
check("a wireless mouse's battery is not mistaken for the computer's", bt.get("percent") != 5 and bt.get("percent") != 44, bt)
(SYS / "class/power_supply/AC/online").write_text("1\n"); (SYS / "class/power_supply/BAT0/status").write_text("Charging\n")
c, d, _ = req("/api/hardware"); bt = d["battery"]
check("plugged in and charging is reported", bt.get("plugged") is True and bt.get("charging") is True, bt)
shutil.rmtree(SYS / "class/power_supply/BAT0")
c, d, _ = req("/api/hardware")
check("a desktop PC (no battery): says it runs on mains power, shows no battery",
      d["battery"].get("available") is False and "mains" in d["battery"].get("reason", ""), d["battery"])

# =============================================================================
print("\n== 4. volume keys and mute (stand-in PipeWire)")
c, d, _ = req("/api/system/volume/step", {"delta": 5})
check("volume key up: 40% -> 45%", c == 200 and d.get("volume") == 45, (c, d))
for _ in range(30): req("/api/system/volume/step", {"delta": 5})
c, d, _ = req("/api/hardware")
check("holding volume up stops at 100%", d["sound"].get("volume") == 100, d["sound"])
c, d, _ = req("/api/system/volume/step", {"delta": -250})
check("a silly step is refused", c == 400, (c, d))
c, d, _ = req("/api/system/mute", {})
check("mute key mutes, and reports it", d.get("muted") is True, d)
c, d, _ = req("/api/system/mute", {})
check("pressed again, it unmutes", d.get("muted") is False, d)

# =============================================================================
print("\n== 5. Wi-Fi (stand-in NetworkManager)")
c, d, _ = req("/api/hardware")
check("taskbar sees Wi-Fi connected to Home", d["wifi"].get("connected") and d["wifi"].get("network") == "Home", d["wifi"])
c, d, _ = req("/api/wifi/networks")
nets = d.get("networks", [])
names = [n["ssid"] for n in nets]
check("lists the networks nearby, connected one first", names[:1] == ["Home"] and nets[0]["active"], names)
check("a name with ':' in it survives (Cafe: Guest)", "Cafe: Guest" in names, names)
check("the same network seen twice is listed once, with its best signal",
      names.count("Neighbour") == 1 and [n for n in nets if n["ssid"] == "Neighbour"][0]["signal"] == 55, nets)
check("hidden networks (no name) are left out", "" not in names, names)
check("open vs secured is shown", {n["ssid"]: n["secure"] for n in nets} == {"Home": True, "Cafe: Guest": False, "Neighbour": True}, nets)
c, d, _ = req("/api/wifi/connect", {"ssid": "Neighbour", "password": "wrong password"})
nm = json.loads((STATE / "nm.json").read_text())
check("a wrong password: says so plainly, and leaves no broken saved network",
      c == 409 and d.get("error") == "Wrong password for Neighbour." and "Neighbour" not in nm["saved"], (c, d, list(nm["saved"])))
c, d, _ = req("/api/wifi/connect", {"ssid": "Neighbour", "password": "correct horse"})
check("the right password connects, and reports the system's answer",
      c == 200 and d.get("connected") and d.get("network") == "Neighbour", (c, d))
argv = (STATE / "argv.log").read_text()
check("no Wi-Fi password ever appears on a command line (others could read it)",
      "correct horse" not in argv and "wrong password" not in argv and "home-pass-1" not in argv, argv[-300:])
c, d, _ = req("/api/wifi/connect", {"ssid": "Home"})
check("a saved network reconnects without asking for its password", c == 200 and d.get("network") == "Home", (c, d))
c, d, _ = req("/api/wifi/connect", {"ssid": "Cafe: Guest"})
check("an open network connects", c == 200 and d.get("network") == "Cafe: Guest", (c, d))
for bad in [{"ssid": ""}, {"ssid": "x" * 33}, {"ssid": "bad\nname"}, {"ssid": 5},
            {"ssid": "Neighbour", "password": "short"}, {"ssid": "Neighbour", "password": "has\nnewline!!"}]:
    c, d, _ = req("/api/wifi/connect", bad)
    check(f"refused: {json.dumps(bad)[:50]}", c == 400, (c, d))
c, d, _ = req("/api/wifi/forget", {"ssid": "Neighbour"})
nm = json.loads((STATE / "nm.json").read_text())
check("forget removes the saved network", c == 200 and "Neighbour" not in nm["saved"], (c, d))
c, d, _ = req("/api/wifi/forget", {"ssid": "Never Saved"})
check("forgetting an unknown network says so", c == 404, (c, d))
c, d, _ = req("/api/wifi/disconnect", {})
check("disconnect", c == 200 and d.get("connected") is False, (c, d))
c, d, _ = req("/api/wifi/power", {"on": False})
check("Wi-Fi off", d.get("enabled") is False, d)
c, d, _ = req("/api/wifi/networks")
check("with Wi-Fi off, no networks are listed", d.get("networks") == [], d)
c, d, _ = req("/api/wifi/power", {"on": "yes"})
check("Wi-Fi on needs a real true/false", c == 400, (c, d))
req("/api/wifi/power", {"on": True})
c, d, _ = req("/api/wifi/connect", {"ssid": "Home"}, headers={"Origin": "http://evil.example"})
check("another website cannot change your Wi-Fi", c == 403, (c, d))
c, d, _ = req("/api/wifi/networks", cookie=False)
check("locked: Wi-Fi can't be read or changed", c == 401, (c, d))

# =============================================================================
print("\n== 6. Bluetooth (stand-in BlueZ)")
c, d, _ = req("/api/bluetooth/devices")
check("lists the paired speaker", [x["name"] for x in d.get("devices", [])] == ["Desk Speaker"], d)
c, d, _ = req("/api/bluetooth/devices?scan=1")
names = [x["name"] for x in d.get("devices", [])]
check("finding devices shows the nearby headphones and keyboard", {"Headphones", "Keyboard K3"} <= set(names), names)
c, d, _ = req("/api/bluetooth/action", {"action": "pair", "address": "aa:bb:cc:00:00:02"})
hp = [x for x in d.get("devices", []) if x["name"] == "Headphones"]
check("pairing headphones pairs, trusts and connects them", c == 200 and hp and hp[0]["paired"] and hp[0]["connected"], (c, d))
check("the connected device is listed first", d["devices"][0]["name"] == "Headphones", d["devices"])
c, d, _ = req("/api/bluetooth/action", {"action": "disconnect", "address": "AA:BB:CC:00:00:02"})
check("disconnect", c == 200 and not [x for x in d["devices"] if x["name"] == "Headphones"][0]["connected"], d)
c, d, _ = req("/api/bluetooth/action", {"action": "forget", "address": "AA:BB:CC:00:00:02"})
check("forget removes it", "Headphones" not in [x["name"] for x in d.get("devices", [])], d)
c, d, _ = req("/api/bluetooth/action", {"action": "connect", "address": "AA:BB:CC:00:00:03"})
check("connecting an unpaired device fails honestly", c == 409 and "failed" in d.get("error", ""), (c, d))
for bad in [{"action": "pair", "address": "not-an-address"}, {"action": "pair", "address": "AA:BB:CC:00:00:02; reboot"},
            {"action": "explode", "address": "AA:BB:CC:00:00:01"}]:
    c, d, _ = req("/api/bluetooth/action", bad)
    check(f"refused: {json.dumps(bad)[:60]}", c == 400, (c, d))
c, d, _ = req("/api/bluetooth/power", {"on": False})
check("Bluetooth off", d.get("powered") is False, d)
c, d, _ = req("/api/bluetooth/devices?scan=1")
check("with Bluetooth off, nothing is scanned or listed", d.get("devices") == [], d)
stop()

# =============================================================================
print("\n== 7. missing services say so, they never pretend")
shutil.rmtree(BIN); BIN.mkdir()
start()
c, d, h = req("/api/login", {"password": PW}, cookie=False); COOKIE = cookie_of(h)
c, d, _ = req("/api/hardware")
check("no NetworkManager: Wi-Fi explains why", d["wifi"].get("available") is False and "NetworkManager" in d["wifi"]["reason"], d["wifi"])
check("no BlueZ: Bluetooth explains why", d["bluetooth"].get("available") is False and "BlueZ" in d["bluetooth"]["reason"], d["bluetooth"])
check("no PipeWire: sound explains why", d["sound"].get("available") is False, d["sound"])
c, d, _ = req("/api/wifi/connect", {"ssid": "Home"})
check("...and a change is refused, not faked", c == 409, (c, d))
c, d, _ = req("/api/system/volume/step", {"delta": 5})
check("volume key with no sound service is refused, not faked", c == 409, (c, d))
stop()
start(MICRON_PREVIEW="1", MICRON_STATE_DIR=str(HOME / ".micron-preview"))
c, d, _ = req("/api/hardware", cookie=False)
check("in the browser preview every hardware control says it needs the real system",
      all(not v.get("available") and "Linux session" in v.get("reason", "") for v in d.values()), d)
stop()

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
