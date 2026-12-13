"""Unit tests for the new security pieces. Usage:
    python -I test_security_units.py <path to MicronOS repo>
Runs entirely in a temp folder; touches no system file."""
import os, sys, tempfile, time
from pathlib import Path

repo = Path(sys.argv[1]).resolve()
tmp = Path(tempfile.mkdtemp(prefix="micron-units-"))
os.environ["MICRON_STATE_DIR"] = str(tmp / "state")
os.environ["MICRON_HOSTS_FILE"] = str(tmp / "hosts")
os.environ["MICRON_ADBLOCK_DIR"] = str(tmp / "adblock")
os.environ["MICRON_ADBLOCK_REQUEST_DIR"] = str(tmp / "adblock-request")
os.environ["HOME"] = os.environ["USERPROFILE"] = str(tmp / "home")
sys.path.insert(0, str(repo))
import micron_adblock as ab, micron_security as sec, micron_lock as lock

passed = failed = 0
def check(name, ok, info=""):
    global passed, failed
    passed += bool(ok); failed += (not ok)
    print(("PASS " if ok else "FAIL ") + name + (f"  [{info}]" if info and not ok else ""))

# ---- ad blocker: parsing ---------------------------------------------------------
sample = "\n".join([
    "# comment", "127.0.0.1 localhost", "0.0.0.0 0.0.0.0", "0.0.0.0 ads.example.com",
    "0.0.0.0 tracker.example.net # trailing comment", "127.0.0.1 Metrics.Example.ORG.",
    "6.6.6.6 bank.example.com",                 # redirect attempt: must be ignored
    "0.0.0.0 security.ubuntu.com",              # protected: must never be blocked
    "0.0.0.0 dl.google.com", "0.0.0.0 x.update.googleapis.com",
    "0.0.0.0 bad_domain..com", "0.0.0.0 -bad.com", "0.0.0.0 a b c", "0.0.0.0 evil.com\x00x",
    "0.0.0.0 cdn.allowed-site.com", "0.0.0.0 allowed-site.com",
])
got = ab.parse_blocklist(sample, {"allowed-site.com"})
check("keeps real ad and tracker domains", got == ["ads.example.com", "metrics.example.org", "tracker.example.net"], got)
check("ignores lines pointing at a real IP (no redirect possible)", "bank.example.com" not in got)
check("never blocks update / package servers", not any("ubuntu" in d or "google" in d for d in got))
check("allow list removes a site and its subdomains", not any("allowed-site" in d for d in got))
check("rejects malformed names", not any(d.startswith("-") or ".." in d or " " in d for d in got))

# ---- ad blocker: hosts file editing ------------------------------------------------
hosts = Path(os.environ["MICRON_HOSTS_FILE"])
orig = "127.0.0.1 localhost\n::1 ip6-localhost\n192.168.1.5 nas.home\n"
hosts.write_text(orig)
big = "\n".join(f"0.0.0.0 ad{i}.example.com" for i in range(1500))
try:
    ab.turn_on("0.0.0.0 a.example.com\n"); check("refuses a list with too few domains", False)
except ValueError as e:
    check("refuses a list with too few domains", "refused" in str(e))
check("refused list left /etc/hosts untouched", hosts.read_text() == orig)
st = ab.turn_on(big)
text = hosts.read_text()
check("turn on writes the managed block", st["enabled"] and st["domains"] == 1500, st)
check("every blocked name is blocked for IPv6 too", any(l.startswith(":: ") and "ad0.example.com" in l for l in text.splitlines())
      and sum(len(l.split()) - 1 for l in text.splitlines() if l.startswith(":: ")) == 1500)
check("turn on keeps the owner's own lines", text.startswith(orig.rstrip("\n")) and "nas.home" in text)
ab.turn_on(big)
check("turning on twice does not duplicate", hosts.read_text().count(ab.BEGIN) == 1)
st = ab.turn_off()
check("turn off removes only our block", hosts.read_text() == orig and not st["enabled"], repr(hosts.read_text()[:120]))

# ---- ad blocker: the request from the unprivileged side -----------------------------
req = Path(os.environ["MICRON_ADBLOCK_REQUEST_DIR"]); req.mkdir(parents=True)
Path(os.environ["MICRON_ADBLOCK_DIR"]).mkdir(parents=True, exist_ok=True)
(Path(os.environ["MICRON_ADBLOCK_DIR"]) / "last-list.txt").write_text(big)
(req / "request").write_text("bogus\n")
try:
    ab.apply_request(); check("unknown request word refused", False)
except ValueError:
    check("unknown request word refused", True)
(req / "request").write_text("off\n")
check("request 'off' applied", ab.apply_request()["enabled"] is False)
if hasattr(os, "symlink") and os.name != "nt":
    (req / "request").unlink(); (tmp / "secret").write_text("on\n")
    os.symlink(tmp / "secret", req / "request")
    try:
        ab.apply_request(); check("symlinked request refused", False)
    except OSError:
        check("symlinked request refused", True)
    (req / "request").unlink()
    os.mkfifo(req / "request")
    t0 = time.time()
    try:
        ab.apply_request(); check("FIFO request refused without hanging", False)
    except (OSError, ValueError):
        check("FIFO request refused without hanging", time.time() - t0 < 2)
else:
    print("SKIP symlink / FIFO request tests (need Linux)")

# ---- other accounts on the same machine --------------------------------------------
proc = tmp / "proc"; (proc / "net").mkdir(parents=True)
# Real /proc/net/tcp format. Server 127.0.0.1:8710 (0x2206). Clients on 51000
# (0xC738, uid 1000 = owner) and 51001 (0xC739, uid 1001 = someone else).
(proc / "net" / "tcp").write_text(
    "  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode\n"
    "   0: 0100007F:2206 00000000:0000 0A 00000000:00000000 00:00000000 00000000  1000        0 11111 1 0000000000000000 100 0 0 10 0\n"
    "   1: 0100007F:C738 0100007F:2206 01 00000000:00000000 00:00000000 00000000  1000        0 22222 1 0000000000000000 20 4 30 10 -1\n"
    "   2: 0100007F:2206 0100007F:C738 01 00000000:00000000 00:00000000 00000000  1000        0 33333 1 0000000000000000 20 4 30 10 -1\n"
    "   3: 0100007F:C739 0100007F:2206 01 00000000:00000000 00:00000000 00000000  1001        0 44444 1 0000000000000000 20 4 30 10 -1\n")
(proc / "net" / "tcp6").write_text(
    "  sl  local_address                         remote_address                        st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode\n"
    "   0: 00000000000000000000000001000000:C73A 00000000000000000000000001000000:2206 01 00000000:00000000 00:00000000 00000000  1002        0 55555 1 0000000000000000 20 4 30 10 -1\n")
check("finds the owner's own connection", sec.peer_uid(51000, 8710, proc) == 1000)
check("identifies another account's connection", sec.peer_uid(51001, 8710, proc) == 1001)
check("reads IPv6 (::1) connections too", sec.peer_uid(51002, 8710, proc) == 1002)
check("unknown connection -> None (server then refuses)", sec.peer_uid(50000, 8710, proc) is None)
check("does not confuse the server's own socket", sec.peer_uid(8710, 51000, proc) == 1000)

# ---- sessions ------------------------------------------------------------------------
lock.set_password("correct horse 9")
t = lock.issue_token(now=1000.0)
check("fresh session valid", lock.token_valid(t, 600, now=1001.0))
check("active session stays valid", lock.token_valid(t, 600, now=1500.0) and lock.token_valid(t, 600, now=2000.0))
check("idle session expires", not lock.token_valid(t, 600, now=2700.0))
check("expired session never comes back", not lock.token_valid(t, 0, now=2001.0))
t = lock.issue_token(now=0.0)
check("12-hour cap even when active", not lock.token_valid(t, 0, now=12 * 3600 + 1.0))
t = lock.issue_token()
sid, sig = t.split(".")
check("forged signature refused", not lock.token_valid(sid + "." + "0" * len(sig)))
check("made-up session refused", not lock.token_valid("abc.def"))
lock.revoke(t)
check("revoked session refused", not lock.token_valid(t))
t2 = lock.issue_token(); lock.set_password("another pass 10")
check("changing the password ends every session", not lock.token_valid(t2))
check("old password no longer works", not lock.verify("correct horse 9") and lock.verify("another pass 10"))
try:
    lock.set_password("short"); check("short password refused", False)
except ValueError:
    check("short password refused", True)
if os.name != "nt":
    check("lock file is private (0600)", (os.stat(Path(os.environ["MICRON_STATE_DIR"]) / "lock.json").st_mode & 0o777) == 0o600)

# ---- security log ----------------------------------------------------------------------
sec.log_event("login-failed", "wrong password")
sec.log_event("refused", "request from another website", origin="https://evil.example")
ev = sec.recent()
check("events are logged newest first", ev[0]["kind"] == "refused" and ev[1]["kind"] == "login-failed", ev[:2])

print(f"\n{passed}/{passed + failed} passed")
sys.exit(1 if failed else 0)
