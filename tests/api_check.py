"""API-level checks against a running preview on 127.0.0.1:PORT.
Usage: python -I api_check.py <port> <preview home dir>"""
import json, os, sys, urllib.request, urllib.error
from pathlib import Path

PORT, HOME = int(sys.argv[1]), Path(sys.argv[2])
BASE = f"http://127.0.0.1:{PORT}"
SAME = {"Origin": BASE, "Content-Type": "application/json"}
res = []


def call(method, path, body=None, headers=None):
    h = dict(SAME if method == "POST" else {}, **(headers or {}))
    r = urllib.request.Request(BASE + path, method=method, headers=h,
                               data=json.dumps(body).encode() if body is not None else None)
    try:
        with urllib.request.urlopen(r, timeout=8) as resp:
            raw = resp.read()
            try: return resp.status, json.loads(raw), resp.headers
            except ValueError: return resp.status, raw, resp.headers
    except urllib.error.HTTPError as e:
        raw = e.read()
        try: return e.code, json.loads(raw), e.headers
        except ValueError: return e.code, raw, e.headers


def check(name, cond, detail=""):
    res.append(bool(cond)); print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail else ""))


c, d, h = call("GET", "/api/system")
check("system reports preview mode, no assistant", c == 200 and d["mode"] == "preview" and d["assistant"] is False, d.get("mode"))
check("power reported unavailable with a reason", d["power"]["available"] is False and "preview" in d["power"]["reason"])
check("sound reported unavailable with a reason", d["sound"]["available"] is False)
for hdr in ("Content-Security-Policy", "X-Content-Type-Options", "X-Frame-Options", "Referrer-Policy"):
    check(f"header {hdr} present", hdr in h)
check("CSP restricts connections to self", "connect-src 'self'" in h.get("Content-Security-Policy", ""))

c, d, _ = call("GET", "/api/apps")
ids = sorted(a["id"] for a in d["apps"])
check("default apps are the normal set", ids == ["calculator", "chrome", "editor", "files", "settings", "terminal", "viewer"], ids)
check("no AI apps installed", not any(a in ids for a in ("coach", "mentor", "claude")))
chrome = next(a for a in d["apps"] if a["id"] == "chrome")
check("Chrome is native, removable, honestly unavailable here", chrome["kind"] == "native" and chrome["removable"] and not chrome["available"], chrome.get("unavailable_reason"))
check("Files and Settings are system apps", all(a["system"] for a in d["apps"] if a["id"] in ("files", "settings")))

c, d, _ = call("GET", "/api/files/list?path=Documents")
check("Files lists the sample Documents", c == 200 and {"Welcome.txt", "shopping-list.txt", "Notes"} <= {e["name"] for e in d["entries"]})
c, d, _ = call("POST", "/api/files/copy", {"path": "Documents/shopping-list.txt", "dest": "Documents"})
check("copy into same folder makes '(copy)'", c == 200 and d["path"] == "Documents/shopping-list (copy).txt", d)
check("  ...and the copy exists on disk", (HOME / "Documents/shopping-list (copy).txt").read_text() == (HOME / "Documents/shopping-list.txt").read_text())
c, d, _ = call("POST", "/api/files/rename", {"path": "Documents/shopping-list (copy).txt", "name": "parts.txt"})
check("rename", c == 200 and (HOME / "Documents/parts.txt").exists() and not (HOME / "Documents/shopping-list (copy).txt").exists(), d)
c, d, _ = call("POST", "/api/files/rename", {"path": "Documents/parts.txt", "name": "Welcome.txt"})
check("rename onto an existing name is refused (409)", c == 409, c)
c, d, _ = call("POST", "/api/files/move", {"path": "Documents/parts.txt", "dest": "Projects/Enclosure"})
check("move", c == 200 and (HOME / "Projects/Enclosure/parts.txt").exists() and not (HOME / "Documents/parts.txt").exists(), d)
c, d, _ = call("POST", "/api/files/move", {"path": "Projects", "dest": "Projects/Enclosure"})
check("move a folder into itself is refused", c == 400, d)
c, d, _ = call("POST", "/api/files/trash", {"path": "Projects/Enclosure/parts.txt"})
check("trash moves the file out", c == 200 and not (HOME / "Projects/Enclosure/parts.txt").exists(), d)
# listdir, not exists(): the full path can pass Windows' 260-character limit
check("  ...into a freedesktop Trash with .trashinfo", "parts.txt.trashinfo" in os.listdir(HOME / ".local/share/Trash/info"))
c, d, _ = call("GET", "/api/files/trash")
item = next((i for i in d["items"] if i["name"] == "parts.txt"), None)
check("Trash lists it with where it came from", item and item["original"] == "Projects/Enclosure/parts.txt", item)
c, d, _ = call("POST", "/api/files/restore", {"id": item["id"]})
check("restore puts it back", c == 200 and (HOME / "Projects/Enclosure/parts.txt").exists(), d)
c, d, _ = call("POST", "/api/files/mkdir", {"parent": "Documents", "name": "Drafts"})
check("new folder", c == 200 and (HOME / "Documents/Drafts").is_dir(), d)

for p in (".micron/settings.json", ".local/share/Trash", "../", "Documents/../../x", ".ssh/id_rsa"):
    c, d, _ = call("GET", "/api/files/read?path=" + urllib.request.quote(p))
    check(f"read refused: {p}", c in (400, 404, 409) and c != 200, c)
c, d, _ = call("POST", "/api/files/write", {"path": ".bashrc", "text": "echo pwned"})
check("write to a dotfile refused", c == 409 and not (HOME / ".bashrc").exists(), d)
c, d, _ = call("POST", "/api/files/rename", {"path": "Documents/Welcome.txt", "name": ".hidden"})
check("rename to a hidden name refused", c == 409, d)
c, d, _ = call("POST", "/api/files/write", {"path": "Documents/x.txt", "text": "x"}, {"Origin": "https://evil.example"})
check("cross-site write refused", c == 403 and not (HOME / "Documents/x.txt").exists(), c)

c, d, h = call("GET", "/api/files/raw?path=Pictures/workbench.svg")
check("raw image served sandboxed", c == 200 and "sandbox" in h.get("Content-Security-Policy", ""), h.get("Content-Security-Policy"))

c, d, _ = call("POST", "/api/power", {"action": "shutdown"})
check("power refused in preview (409)", c == 409, d)
c, d, _ = call("POST", "/api/apps/launch", {"id": "chrome"})
check("native launch refused in preview", c == 409, d)
c, d, _ = call("POST", "/api/terminal/open", {})
check("legacy terminal route refused in preview", c == 409, d)
c, d, _ = call("POST", "/api/system/volume", {"volume": 40})
check("volume refused in preview", c == 409, d)
c, d, _ = call("POST", "/api/files/open-native", {"path": "Documents/Welcome.txt"})
check("open-with-system refused in preview", c == 409, d)

c, d, _ = call("POST", "/api/settings", {"accent": "neon"})
check("invalid setting refused", c == 400, d)
c, d, _ = call("POST", "/api/settings", {"nonsense": 1})
check("unknown setting refused", c == 400, d)

c, d, _ = call("POST", "/api/apps/uninstall", {"id": "files"})
check("system app cannot be uninstalled", c == 409, d)
c, d, _ = call("POST", "/api/apps/uninstall", {"id": "calculator"})
c2, d2, _ = call("GET", "/api/apps")
check("uninstall Calculator removes it", c == 200 and "calculator" not in [a["id"] for a in d2["apps"]] and any(u["id"] == "calculator" for u in d2["uninstalled"]))
c, d, _ = call("POST", "/api/apps/restore", {"id": "calculator"})
c2, d2, _ = call("GET", "/api/apps")
check("reinstall brings it back", c == 200 and "calculator" in [a["id"] for a in d2["apps"]])

print(f"\n{sum(res)}/{len(res)} passed")
sys.exit(0 if all(res) else 1)
