#!/usr/bin/env python3
"""Micron OS ad blocker: free, system-wide, no account, no subscription.

How it works: a public list of ad and tracker domains (StevenBlack/hosts,
MIT licence, built from AdAway, URLhaus, Peter Lowe's list and others) is
written into /etc/hosts, pointing each domain at 0.0.0.0. Every program on
the machine asks /etc/hosts first, so ads and trackers fail to load in every
browser and app, not just one. Google Chrome also gets uBlock Origin Lite
(free) for in-page clean-up; see deploy/install-micronos.sh adblock.

Safety, because this edits a system file:
  - Only lines of the form "0.0.0.0 name" or "127.0.0.1 name" with a valid
    host name are accepted. We write 0.0.0.0 ourselves, so a tampered list
    can never send a real site to someone else's server.
  - Update, package and certificate servers can never be blocked, so a bad
    list cannot cut the machine off from security fixes.
  - A download with fewer than 1,000 valid domains is refused (a broken
    download must not quietly switch blocking off), as is one over 30 MB.
  - Our lines live between two marker comments; everything else in
    /etc/hosts is left exactly as it was. "off" removes only our block.
  - The new file is written beside the old one and swapped in atomically.

This runs as root only through micronos-adblock*.service (sandboxed, see
deploy/), from a root-owned copy in /usr/local/lib/micronos. The desktop
server never gets root: it can only drop "on" or "off" into
/var/lib/micronos/adblock-request/request, which a systemd path unit sees.

    micron_adblock.py update | on | off | status | apply-request
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
import urllib.request
from pathlib import Path

SOURCE = "https://raw.githubusercontent.com/StevenBlack/hosts/master/hosts"
HOSTS = Path(os.environ.get("MICRON_HOSTS_FILE", "/etc/hosts"))
STATE = Path(os.environ.get("MICRON_ADBLOCK_DIR", "/var/lib/micronos/adblock"))      # root's cache
# The owner's side: the desktop (unprivileged) writes "request" and "allow.txt"
# here; root only ever READS these two files, carefully (see _read_user_file).
REQ = Path(os.environ.get("MICRON_ADBLOCK_REQUEST_DIR", "/var/lib/micronos/adblock-request"))
BEGIN = "# >>> Micron OS ad blocker (managed; edit allow.txt instead) >>>"
END = "# <<< Micron OS ad blocker <<<"
MAX_BYTES = 30 * 1024 * 1024
MIN_DOMAINS = 1000

_NAME = re.compile(r"^(?=.{1,253}$)([a-z0-9_]([a-z0-9_-]{0,61}[a-z0-9_])?\.)+[a-z][a-z0-9-]{0,62}$")
NEVER_BLOCK = {"localhost", "localhost.localdomain", "local", "broadcasthost",
               "ip6-localhost", "ip6-loopback", "0.0.0.0"}
# Suffixes that keep the machine patched and able to check certificates.
PROTECTED = ("ubuntu.com", "canonical.com", "launchpad.net", "snapcraft.io",
             "debian.org", "dl.google.com", "update.googleapis.com",
             "clients2.google.com", "clients2.googleusercontent.com",
             "raw.githubusercontent.com", "letsencrypt.org", "digicert.com",
             "ocsp.pki.goog", "pki.goog")


def _protected(name: str) -> bool:
    return any(name == s or name.endswith("." + s) for s in PROTECTED)


def parse_blocklist(text: str, allow: set[str] | None = None) -> list[str]:
    allow = allow or set()
    out: set[str] = set()
    for line in text.splitlines():
        line = line.split("#", 1)[0].strip().lower()
        if not line:
            continue
        parts = line.split()
        if len(parts) != 2 or parts[0] not in ("0.0.0.0", "127.0.0.1"):
            continue                               # anything else is ignored
        name = parts[1].rstrip(".")
        if name in NEVER_BLOCK or not _NAME.match(name) or _protected(name):
            continue
        if name in allow or any(name.endswith("." + a) for a in allow):
            continue
        out.add(name)
    return sorted(out)


def parse_allow(text: str) -> set[str]:
    names = set()
    for line in text.splitlines():
        n = line.split("#", 1)[0].strip().lower().rstrip(".")
        if n and _NAME.match(n):
            names.add(n)
    return names


def strip_section(hosts: str) -> str:
    lines, out, inside = hosts.splitlines(), [], False
    for l in lines:
        if l.strip() == BEGIN:
            inside = True; continue
        if l.strip() == END:
            inside = False; continue
        if not inside:
            out.append(l)
    while out and not out[-1].strip():
        out.pop()
    return "\n".join(out) + "\n"


def render(hosts: str, domains: list[str], stamp: str) -> str:
    base = strip_section(hosts)
    block = [BEGIN, f"# {len(domains)} domains, updated {stamp}, from {SOURCE}"]
    # Each name is blocked for IPv4 (0.0.0.0) AND IPv6 (::). With only the
    # IPv4 line, an IPv6 lookup finds nothing here and asks real DNS, which
    # answers for any ad server that has an IPv6 address (found in testing:
    # doubleclick.net). Ten names per line keeps the file, and every lookup
    # that has to read it, small.
    for i in range(0, len(domains), 10):
        names = " ".join(domains[i:i + 10])
        block += [f"0.0.0.0 {names}", f":: {names}"]
    block.append(END)
    return base + "\n" + "\n".join(block) + "\n"


def status(hosts_text: str | None = None) -> dict:
    if hosts_text is None:
        try:
            hosts_text = HOSTS.read_text(errors="replace")
        except OSError as exc:
            return {"enabled": False, "domains": 0, "error": str(exc)}
    inside, count, stamp = False, 0, None
    for l in hosts_text.splitlines():
        s = l.strip()
        if s == BEGIN:
            inside = True
        elif s == END:
            inside = False
        elif inside and s.startswith("0.0.0.0 "):
            count += len(s.split()) - 1
        elif inside and s.startswith("# ") and "updated" in s:
            m = re.search(r"updated (\S+ \S+)", s)
            stamp = m.group(1) if m else None
    return {"enabled": count > 0, "domains": count, "updated": stamp}


def _atomic_write(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".micron-new")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o644)
    with os.fdopen(fd, "w") as f:
        f.write(text)
        f.flush(); os.fsync(f.fileno())
    try:
        os.replace(tmp, path)
    except OSError as exc:
        import errno
        tmp.unlink(missing_ok=True)
        if exc.errno not in (errno.EBUSY, errno.EXDEV):
            raise
        # /etc/hosts is a mount point (containers do this): it cannot be
        # swapped, so rewrite it in place instead.
        with open(path, "r+") as f:
            f.seek(0); f.write(text); f.truncate()
            f.flush(); os.fsync(f.fileno())


def _download() -> str:
    req = urllib.request.Request(SOURCE, headers={"User-Agent": "micronos-adblock"})
    with urllib.request.urlopen(req, timeout=60) as r:   # HTTPS, certificate checked
        data = r.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("blocklist is larger than 30 MB; refused")
    return data.decode("utf-8", errors="replace")


def _read_user_file(path: Path, limit: int) -> str:
    """Read a file the unprivileged side controls, as root, without being
    tricked: no symlinks, no FIFOs or devices (O_NONBLOCK + regular-file
    check), owned by the request folder's owner, and size-capped."""
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    try:
        st = os.fstat(fd)
        import stat as _stat
        if not _stat.S_ISREG(st.st_mode):
            raise ValueError(f"{path.name} is not a regular file")
        # Must belong to the request folder's owner, NOT root: otherwise a
        # hard link to a root-only file (e.g. /etc/shadow) would be accepted.
        if hasattr(os, "getuid") and (st.st_uid != REQ.stat().st_uid or st.st_nlink != 1):
            raise ValueError(f"{path.name} has the wrong owner or is a hard link")
        return os.read(fd, limit).decode("utf-8", "replace")
    finally:
        os.close(fd)


def _allow() -> set[str]:
    try:
        return parse_allow(_read_user_file(REQ / "allow.txt", 200_000))
    except (OSError, ValueError):
        return set()


def turn_on(list_text: str | None = None) -> dict:
    text = list_text if list_text is not None else _download()
    domains = parse_blocklist(text, _allow())
    if len(domains) < MIN_DOMAINS:
        raise ValueError(f"only {len(domains)} valid domains in the download; refused")
    STATE.mkdir(parents=True, exist_ok=True)
    (STATE / "last-list.txt").write_text(text)      # reused by apply-request offline
    _atomic_write(HOSTS, render(HOSTS.read_text(), domains, time.strftime("%Y-%m-%d %H:%M")))
    return status()


def turn_off() -> dict:
    _atomic_write(HOSTS, strip_section(HOSTS.read_text()))
    return status()


def apply_request() -> dict:
    """Read the desktop's request (the only input from the unprivileged side):
    at most 16 bytes, read safely, and only the words 'on' or 'off'."""
    word = _read_user_file(REQ / "request", 16).strip().lower()
    if word == "off":
        return turn_off()
    if word == "on":
        cached = STATE / "last-list.txt"
        try:
            return turn_on()
        except OSError:
            if cached.exists():                   # offline: reuse the last good list
                return turn_on(cached.read_text())
            raise
    raise ValueError("the request must be 'on' or 'off'")   # never echo what was read


def main(argv: list[str]) -> int:
    cmd = argv[1] if len(argv) > 1 else "status"
    try:
        if cmd == "update":                 # the weekly timer: refresh only if on
            res = turn_on() if status()["enabled"] else {"skipped": "blocking is off"}
        elif cmd == "on":
            res = turn_on()
        elif cmd == "off":
            res = turn_off()
        elif cmd == "apply-request":
            res = apply_request()
        elif cmd == "status":
            res = status()
        else:
            print(__doc__); return 2
    except Exception as exc:
        print(json.dumps({"error": str(exc)})); return 1
    print(json.dumps(res)); return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
