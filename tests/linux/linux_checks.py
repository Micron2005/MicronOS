"""MicronOS checks that need real Linux. Runs as root INSIDE a throwaway
ubuntu:24.04 container; /src is the repo (read-only), /tests this folder.
Two real accounts: 'owner' runs the desktop, 'other' is someone else."""
import json, os, socket, subprocess, sys, time
from pathlib import Path

APP = Path("/opt/micronos")
passed = failed = 0
def check(name, ok, info=""):
    global passed, failed
    passed += bool(ok); failed += (not ok)
    print(("PASS " if ok else "FAIL ") + name + (f"  [{str(info)[:300]}]" if info and not ok else ""), flush=True)

def sh(cmd, user=None, timeout=60, **kw):
    if user:
        cmd = ["runuser", "-u", user, "--"] + cmd
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, **kw)

def curl(path, user="owner", body=None, cookie=None):
    cmd = ["curl", "-s", "-o", "/tmp/out-" + user, "-w", "%{http_code}", "http://127.0.0.1:8710" + path]
    if body is not None:
        cmd += ["-X", "POST", "-H", "Content-Type: application/json", "-d", json.dumps(body)]
    if cookie:
        cmd += ["-H", "Cookie: mos_session=" + cookie]
    r = sh(cmd, user=user)
    try:
        data = json.loads(Path("/tmp/out-" + user).read_text() or "{}")
    except (OSError, ValueError):
        data = {}
    return int(r.stdout or 0), data

print("== 1. unit tests as a normal Linux user (symlink + FIFO tests run here)")
r = sh(["python3", "-I", "/tests/test_security_units.py", str(APP)], user="owner", timeout=300)
print(r.stdout[-2500:], r.stderr[-800:])
check("security unit tests pass on Linux", r.returncode == 0)
check("symlink / FIFO request tests actually ran", "SKIP" not in r.stdout)

print("\n== 2. the real server, on Linux, run by 'owner'")
env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": "/home/owner", "USER": "owner",
       "MICRON_STATE_DIR": "/home/owner/.micron", "MICRON_ASSISTANT_MODULE": "",
       "MICRON_FIRST_BOOT": "off",   # first-boot setup has its own suite: hw/hardware_checks.py
       "LANG": "C.UTF-8"}
srv = subprocess.Popen(["runuser", "-u", "owner", "--", "env", *[f"{k}={v}" for k, v in env.items()],
                        "python3", str(APP / "run_server.py"), "--host", "127.0.0.1", "--port", "8710"],
                       cwd=APP, stdout=open("/tmp/server.log", "w"), stderr=subprocess.STDOUT)
for _ in range(60):
    try:
        socket.create_connection(("127.0.0.1", 8710), 0.5).close(); break
    except OSError:
        time.sleep(0.25)
time.sleep(0.5)

c, d = curl("/api/settings", "owner")
check("owner's own account can use the desktop", c == 200, (c, d))
c, d = curl("/api/settings", "other")
check("ANOTHER account on the same computer is refused", c == 403, (c, d))
c, d = curl("/api/files/list?path=", "other")
check("...including reading the owner's files", c == 403, (c, d))
c, d = curl("/api/settings", "root")
check("even root's browser is refused (it is not the owner)", c == 403, (c, d))
log = Path("/home/owner/.micron/security.log").read_text()
check("refused account logged with its uid", '"uid": "%d"' % int(sh(["id", "-u", "other"]).stdout) in log, log[-300:])
mode = oct(Path("/home/owner/.micron/security.log").stat().st_mode & 0o777)
check("security log is private (0600)", mode == "0o600", mode)

c, d = curl("/api/files/list?path=Documents")
check("Files lists real Linux folders", c == 200 and any(e["name"] == "Welcome.txt" for e in d.get("entries", [])), d)
os.symlink("/etc", "/home/owner/Documents/etc-link")
c, d = curl("/api/files/list?path=Documents")
check("a symlink out of home is not listed", c == 200 and not any(e["name"] == "etc-link" for e in d.get("entries", [])), d)
c, d = curl("/api/files/read?path=Documents/etc-link/passwd")
check("reading through a symlink out of home is refused", c in (400, 403, 404), (c, d))
c, d = curl("/api/files/read?path=.bashrc")
check("hidden files refused on Linux too", c in (400, 403, 404, 409) and "hidden" in d.get("error", ""), (c, d))
c, d = curl("/api/files/trash", body={"path": "Documents/shopping-list.txt"})
info = list(Path("/home/owner/.local/share/Trash/info").glob("*.trashinfo"))
check("Trash follows the Linux (freedesktop) layout", c == 200 and info and
      "Path=/home/owner/Documents/shopping-list.txt" in info[0].read_text(), (c, d))
c, d = curl("/api/files/restore", body={"id": info[0].stem if info else ""})
check("restore from Trash puts the file back",
      c == 200 and Path("/home/owner/Documents/shopping-list.txt").exists(), (c, d))

c, d = curl("/api/setlock", body={"password": "linux-lock-1"})
lock = Path("/home/owner/.micron/lock.json")
check("lock file is private (0600) on a real Linux filesystem",
      lock.exists() and oct(lock.stat().st_mode & 0o777) == "0o600", oct(lock.stat().st_mode & 0o777) if lock.exists() else "missing")
r = sh(["curl", "-s", "-c", "/tmp/jar", "-o", "/dev/null", "-X", "POST", "-H", "Content-Type: application/json",
        "-d", '{"password":"linux-lock-1"}', "http://127.0.0.1:8710/api/login"], user="owner")
jar = Path("/tmp/jar").read_text() if Path("/tmp/jar").exists() else ""
tok = jar.strip().split("\t")[-1] if "mos_session" in jar else None
check("unlock works on Linux", bool(tok), jar)

c, d = curl("/api/security", cookie=tok)
rep = {i["id"]: i for i in d.get("report", [])}
print("   security report inside the container:")
for i in d.get("report", []):
    print(f"     [{i['status']:>4}] {i['label']}: {i['detail']}" + (f"  -> {i['fix']}" if i["fix"] else ""))
check("report says other accounts are refused (Linux check active)", rep.get("accounts", {}).get("status") == "ok", rep.get("accounts"))
check("report reads the firewall honestly (not installed here = warn)", rep.get("firewall", {}).get("status") == "warn")
check("report reads auto-updates honestly", rep.get("updates", {}).get("status") in ("ok", "warn"))
check("report: Secure Boot / disk give a real answer, not a fake ok",
      rep.get("secureboot", {}).get("status") in ("na", "warn") and rep.get("disk", {}).get("status") in ("na", "warn", "ok"))
check("report: ad blocker 'not installed' before the role runs", rep.get("adblock", {}).get("status") == "warn", rep.get("adblock"))

Path("/usr/local/bin/xterm").write_text("#!/bin/sh\nid -un > /tmp/terminal-launched\n")
os.chmod("/usr/local/bin/xterm", 0o755)
c, d = curl("/api/apps", cookie=tok)
term = next((a for a in d.get("apps", []) if a["id"] == "terminal"), {})
chrome = next((a for a in d.get("apps", []) if a["id"] == "chrome"), {})
check("Terminal shows as available when a terminal is installed", term.get("available") is True, term)
check("Chrome shows as not installed, with the install command", chrome.get("available") is False and
      "install-micronos.sh chrome" in chrome.get("unavailable_reason", ""), chrome)
c, d = curl("/api/apps/launch", body={"id": "terminal"}, cookie=tok)
time.sleep(1)
launched = Path("/tmp/terminal-launched")
check("launching Terminal really starts it, as the owner", c == 200 and launched.exists() and
      launched.read_text().strip() == "owner", (c, d))
c, d = curl("/api/apps/launch", body={"id": "chrome"}, cookie=tok)
check("launching Chrome when not installed: honest error, no fake success", c in (404, 409), (c, d))
c, d = curl("/api/power", body={"action": "shutdown"}, cookie=tok)
check("shut down without logind: refused honestly (not 200)", c in (409, 504), (c, d))
c, d = curl("/api/system", cookie=tok)
check("sound without PipeWire: reported as unavailable", d.get("sound", {}).get("available") is False, d.get("sound"))
srv.terminate(); srv.wait(10)

print("\n== 3. ad blocker, as the install role sets it up")
for dname, owner in [("/usr/local/lib/micronos", "root"), ("/var/lib/micronos/adblock", "root"),
                     ("/var/lib/micronos/adblock-request", "owner")]:
    sh(["install", "-d", "-m", "0755", "-o", owner, "-g", owner, dname])
sh(["install", "-m", "0644", "-o", "root", "-g", "root", str(APP / "micron_adblock.py"), "/usr/local/lib/micronos/"])
REQ = Path("/var/lib/micronos/adblock-request")
AB = ["python3", "-I", "/usr/local/lib/micronos/micron_adblock.py"]
before = Path("/etc/hosts").read_text()
def resolve(name):
    """Every address a program could get, IPv4 and IPv6, the way browsers ask."""
    out = set()
    for fam in ("ahostsv4", "ahostsv6"):
        out |= {l.split()[0] for l in sh(["getent", fam, name]).stdout.splitlines() if l.strip()}
    return sorted(out)
BLOCKED = ["0.0.0.0", "::"]
def blocked(name):
    got = resolve(name)
    return bool(got) and all(a in ("0.0.0.0", "::", "::ffff:0.0.0.0") for a in got)

sh(["sh", "-c", f"echo on > {REQ}/request"], user="owner")
t0 = time.time(); r = sh(AB + ["apply-request"], timeout=180); took = time.time() - t0
st = json.loads(r.stdout or "{}")
check(f"turning on downloads the real list and blocks (took {took:.0f}s)", st.get("enabled") and st.get("domains", 0) > 50000, r.stdout + r.stderr)
print(f"   {st.get('domains', 0):,} domains blocked")
hosts = Path("/etc/hosts").read_text()
check("the container's own /etc/hosts lines are kept", all(l in hosts for l in before.strip().splitlines()))
for ad in ["doubleclick.net", "ad.doubleclick.net", "googleadservices.com"]:
    check(f"{ad} blocked over IPv4 AND IPv6", blocked(ad), resolve(ad))
got = resolve("example.com")
check("a normal site still resolves to its real address", got and not blocked("example.com"), got)
for keep in ["security.ubuntu.com", "dl.google.com", "clients2.google.com"]:
    check(f"{keep} is never blocked", f" {keep}\n" not in hosts)
t0 = time.time()
for _ in range(200):
    socket.getaddrinfo("example.com", 443)
per = (time.time() - t0) / 200 * 1000
check(f"lookups stay fast with the big hosts file ({per:.1f} ms each)", per < 50, per)
print(f"   /etc/hosts is {Path('/etc/hosts').stat().st_size / 1e6:.1f} MB")

# attacks from the unprivileged side
(REQ / "request").unlink()
sh(["ln", "-s", "/etc/shadow", str(REQ / "request")], user="owner")
r = sh(AB + ["apply-request"])
check("symlink to /etc/shadow as the request: refused", r.returncode != 0 and "root:" not in r.stdout + r.stderr, r.stdout)
sh(["rm", "-f", str(REQ / "request")], user="owner")
r = sh(["ln", "/etc/shadow", str(REQ / "request")], user="owner")
if r.returncode == 0:
    r = sh(AB + ["apply-request"])
    check("hard link to /etc/shadow as the request: refused, nothing echoed",
          r.returncode != 0 and "root:" not in r.stdout + r.stderr and "$" not in r.stdout, r.stdout)
else:
    check("hard link to /etc/shadow not even possible (kernel protected_hardlinks)", "Operation not permitted" in r.stderr, r.stderr)
sh(["rm", "-f", str(REQ / "request")], user="owner")
sh(["mkfifo", str(REQ / "request")], user="owner")
t0 = time.time(); r = sh(AB + ["apply-request"], timeout=20)
check("a FIFO as the request: refused without hanging", r.returncode != 0 and time.time() - t0 < 5)
sh(["rm", "-f", str(REQ / "request")], user="owner")
sh(["sh", "-c", f"printf 'on; rm -rf /\\n' > {REQ}/request"], user="owner")
r = sh(AB + ["apply-request"])
check("junk in the request: refused", r.returncode != 0 and Path("/etc/hosts").exists())

# allow a site
sh(["sh", "-c", f"echo doubleclick.net > {REQ}/allow.txt; echo on > {REQ}/request"], user="owner")
r = sh(AB + ["apply-request"], timeout=180)
check("allowing a site unblocks it and its subdomains",
      not blocked("doubleclick.net") and not blocked("ad.doubleclick.net")
      and blocked("googleadservices.com"), r.stdout + r.stderr)
r = sh(AB + ["update"], timeout=180)
check("weekly update refreshes when on", json.loads(r.stdout or "{}").get("enabled"), r.stdout)
sh(["sh", "-c", f"echo off > {REQ}/request"], user="owner")
r = sh(AB + ["apply-request"])
check("turning off restores /etc/hosts exactly", Path("/etc/hosts").read_text().strip() == before.strip(), r.stdout)
check("...and ad domains resolve normally again", not blocked("googleadservices.com"))
r = sh(AB + ["update"], timeout=60)
check("weekly update does nothing while off", "skipped" in r.stdout, r.stdout)

print("\n== 4. systemd units")
os.symlink(APP, "/home/owner/micron-os")
for u in ["micronos-adblock.service", "micronos-adblock-apply.service", "micronos-adblock.path", "micronos-adblock.timer"]:
    sh(["install", "-m", "0644", str(APP / "deploy" / u), f"/etc/systemd/system/{u}"])
sh(["install", "-m", "0644", str(APP / "deploy/micronos.service"), "/etc/systemd/system/micronos@.service"])
r = sh(["systemd-analyze", "verify", "micronos@owner.service", "micronos-adblock.service",
        "micronos-adblock-apply.service", "micronos-adblock.path", "micronos-adblock.timer"])
out = "\n".join(l for l in (r.stdout + r.stderr).splitlines() if "micronos" in l)
print("   " + (out or "(no warnings about micronos units)"))
check("systemd accepts every unit file (systemd-analyze verify)", r.returncode == 0 and not out, out or r.stderr[-500:])

print(f"\n{passed}/{passed + failed} passed")
sys.exit(1 if failed else 0)
