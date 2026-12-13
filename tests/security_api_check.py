"""Live checks of the hardening against a running preview. Usage:
    python -I security_api_check.py <port>
Sets a lock password in the PREVIEW sandbox and removes it again at the end."""
import json, sys, urllib.request, urllib.error

PORT = int(sys.argv[1]); BASE = f"http://127.0.0.1:{PORT}"
passed = failed = 0
def check(name, ok, info=""):
    global passed, failed
    passed += bool(ok); failed += (not ok)
    print(("PASS " if ok else "FAIL ") + name + (f"  [{info}]" if info and not ok else ""))

def req(path, body=None, cookie=None, headers=None):
    h = {"Content-Type": "application/json"} if body is not None else {}
    if cookie: h["Cookie"] = "mos_session=" + cookie
    h.update(headers or {})
    r = urllib.request.Request(BASE + path, data=None if body is None else json.dumps(body).encode(),
                               headers=h, method="POST" if body is not None else "GET")
    try:
        with urllib.request.urlopen(r, timeout=20) as resp:
            return resp.status, resp.headers, resp.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers, e.read()

def cookie_of(headers):
    for v in headers.get_all("Set-Cookie") or []:
        if v.startswith("mos_session="):
            return v.split(";")[0].split("=", 1)[1]

def js(b):
    try: return json.loads(b)
    except ValueError: return {}

# ---- page policy ---------------------------------------------------------------------
c, h, body = req("/")
csp = h.get("Content-Security-Policy", "")
script_src = [d for d in csp.split(";") if d.strip().startswith("script-src")][0]
check("CSP: scripts only from Micron OS's own files", "'unsafe-inline'" not in script_src and "'self'" in script_src, script_src)
check("CSP: Trusted Types required", "require-trusted-types-for 'script'" in csp)
check("shell page has no inline script", b"<script>" not in body)
for app in ["files", "editor", "viewer", "calculator", "settings"]:
    c, h, b = req(f"/apps/{app}/")
    c2, h2, _ = req(f"/apps/{app}/app.js")
    check(f"{app}: no inline script, app.js served as JavaScript",
          c == 200 and b"<script>" not in b and c2 == 200 and "javascript" in h2.get("Content-Type", ""))

# ---- lock: set, sessions, change, remove ------------------------------------------------
c, _, b = req("/api/session")
check("session endpoint: no lock yet", c == 200 and js(b)["locked"] is False, b)
c, _, b = req("/api/setlock", {"password": "short"})
check("lock refuses a short password", c == 400)
c, h, b = req("/api/setlock", {"password": "first-pass-1"})
tok = cookie_of(h)
check("lock set; this browser gets a session", c == 200 and tok, b)
c, _, _ = req("/api/settings")
check("without a session: 401", c == 401)
c, _, b = req("/api/settings", cookie=tok)
check("with the session: 200", c == 200, b)
c, h, b = req("/")
check("locked page is the login page", b"Enter" in b and b"/shell/login.js" in b)
c, h, b = req("/shell/login.js")
check("login script loads while locked", c == 200 and b"api/login" in b)
c, _, _ = req("/shell/desktop.js")
check("desktop script does NOT load while locked", c == 401)

c, _, b = req("/api/setlock", {"password": "second-pass-2", "current": "wrong"}, cookie=tok)
check("changing the lock with the wrong current password: refused", c == 403, b)
c, _, b = req("/api/setlock", {"password": "", "current": ""}, cookie=tok)
check("removing the lock without the current password: refused", c == 403, b)
c, h, b = req("/api/setlock", {"password": "second-pass-2", "current": "first-pass-1"}, cookie=tok)
tok2 = cookie_of(h)
check("changing the lock with the right password works", c == 200 and tok2, b)
c, _, _ = req("/api/settings", cookie=tok)
check("old session ended by the password change", c == 401)
c, _, _ = req("/api/settings", cookie=tok2)
check("new session works", c == 200)

c, _, _ = req("/api/logout", {}, cookie=tok2)
c, _, _ = req("/api/settings", cookie=tok2)
check("lock revokes the session on the server (copied cookie is useless)", c == 401)
c, _, b = req("/api/login", {"password": "nope-nope"})
check("wrong password: 401", c == 401)
c, h, b = req("/api/login", {"password": "second-pass-2"})
tok3 = cookie_of(h)
check("right password: unlocked", c == 200 and tok3)
c, _, b = req("/api/session/ping", {}, cookie=tok3)
check("activity ping accepted", c == 200)
c, _, b = req("/api/settings", {"auto_lock_minutes": 7}, cookie=tok3)
check("auto-lock refuses values outside the list", c == 400)
c, _, b = req("/api/settings", {"auto_lock_minutes": True}, cookie=tok3)
check("auto-lock refuses true/false", c == 400)
c, _, b = req("/api/settings", {"auto_lock_minutes": 5}, cookie=tok3)
check("auto-lock set to 5 minutes", c == 200 and js(b).get("auto_lock_minutes") == 5, b)
c, _, b = req("/api/session", cookie=tok3)
check("session reports the idle limit", js(b).get("idle_s") == 300, b)

# ---- refused requests get logged ---------------------------------------------------------
c, _, _ = req("/api/files/write", {"path": "x.txt", "text": "x"}, cookie=tok3,
              headers={"Origin": "https://evil.example"})
check("cross-site write still refused", c == 403)
c, _, _ = req("/api/settings", cookie=tok3, headers={"Host": "evil.example:8710"})
check("DNS-rebinding Host still refused", c == 403)

# ---- security report + log -----------------------------------------------------------------
c, _, b = req("/api/security", cookie=tok3)
d = js(b)
ids = {i["id"]: i for i in d.get("report", [])}
check("security report served", c == 200 and {"network", "web", "scripts", "lock", "autolock", "adblock", "firewall", "disk"} <= set(ids), list(ids))
check("report: lock on, auto-lock 5 min", ids["lock"]["status"] == "ok" and "5 minutes" in ids["autolock"]["detail"])
check("report: OS checks honestly marked not-checked in the preview",
      all(ids[k]["status"] == "na" for k in ("firewall", "updates", "disk", "secureboot", "accounts", "adblock")))
kinds = [e["kind"] for e in d.get("events", [])]
for k in ["lock-set", "lock-change-refused", "lock-changed", "locked", "login-failed", "unlocked", "refused"]:
    check(f"event logged: {k}", k in kinds, kinds[:12])
check("cross-site attempt logged with its origin", any(e.get("origin") == "https://evil.example" for e in d["events"]))

# ---- ad blocker in the preview: honest, never fake ------------------------------------------
c, _, b = req("/api/adblock", cookie=tok3)
check("ad blocker: says it needs the Linux session", c == 200 and js(b)["available"] is False and "Linux" in js(b)["reason"], b)
c, _, b = req("/api/adblock", {"enabled": True}, cookie=tok3)
check("ad blocker: turning on in the preview is refused, not faked", c == 409, b)

# ---- power never fakes success -----------------------------------------------------------
c, _, b = req("/api/power", {"action": "shutdown"}, cookie=tok3)
check("power still refused in the preview", c == 409)

# ---- clean up: remove the lock (needs the current password) -----------------------------------
c, _, b = req("/api/setlock", {"password": "", "current": "second-pass-2"}, cookie=tok3)
check("lock removed with the current password", c == 200 and js(b)["locked"] is False, b)
req("/api/settings", {"auto_lock_minutes": 10})

print(f"\n{passed}/{passed + failed} passed")
sys.exit(1 if failed else 0)
