"""Look at the new screens in a browser: the real server with the stand-in
hardware, fresh (so it starts at first-boot setup). A small relay on :8712
forwards to the server's 127.0.0.1:8711; the container publishes it only on
the PC's own 127.0.0.1."""
import os, shutil, socket, subprocess, sys, threading, time
from pathlib import Path
SRC, T = Path("/src"), Path("/t")
W = Path("/tmp/demo"); shutil.rmtree(W, ignore_errors=True); W.mkdir()
APP = W / "app"; shutil.copytree(SRC, APP, ignore=shutil.ignore_patterns(".git", ".preview", "__pycache__"))
BIN = W / "bin"; shutil.copytree(T / "fakebin", BIN)
for f in BIN.iterdir(): f.chmod(0o755)
(W / "fake").mkdir(); (W / "home").mkdir()
shutil.copytree(SRC / "preview/sample", W / "home", dirs_exist_ok=True)
S = W / "sys/class"
for d, kv in {"backlight/amdgpu_bl1": {"max_brightness": "255", "brightness": "180", "type": "raw"},
              "power_supply/BAT0": {"type": "Battery", "capacity": "76", "status": "Discharging"},
              "power_supply/AC": {"type": "Mains", "online": "0"}}.items():
    (S / d).mkdir(parents=True)
    for k, v in kv.items(): (S / d / k).write_text(v + "\n")
env = {"PATH": f"{BIN}:/usr/bin:/bin", "HOME": str(W / "home"), "MICRON_STATE_DIR": str(W / "home/.micron"),
       "MICRON_ASSISTANT_MODULE": "", "MICRON_SYSFS": str(W / "sys"), "FAKE_HW": str(W / "fake"), "LANG": "C.UTF-8"}
subprocess.Popen([sys.executable, "-E", "-s", str(APP / "run_server.py"), "--host", "127.0.0.1", "--port", "8711"], cwd=APP, env=env)
def pipe(a, b):
    try:
        while (d := a.recv(65536)): b.sendall(d)
    except OSError: pass
    finally:
        for s in (a, b):
            try: s.shutdown(socket.SHUT_RDWR)
            except OSError: pass
ls = socket.socket(); ls.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1); ls.bind(("0.0.0.0", 8712)); ls.listen(64)
print("demo ready", flush=True)
while True:
    c, _ = ls.accept()
    try: u = socket.create_connection(("127.0.0.1", 8711))
    except OSError: c.close(); continue
    threading.Thread(target=pipe, args=(c, u), daemon=True).start()
    threading.Thread(target=pipe, args=(u, c), daemon=True).start()
