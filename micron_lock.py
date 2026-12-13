"""Micron OS lock: password and sessions, checked on the server.

  - The password is stored as a salted PBKDF2 hash (0600), never as itself,
    and verified in constant time.
  - Sessions live in the server's memory only. A session id is random and
    signed with a key that exists only in memory, so nothing on disk can be
    stolen to forge one, and restarting the server ends every session.
  - Locking revokes the session on the server; a copied cookie stops working
    at once. Sessions also end after an idle limit (Settings > Auto-lock) and
    after 12 hours at most.
  - Changing or removing the password needs the current password and ends
    every other session.

Scope, honestly: this is the lock on the front door. It does not encrypt the
disk (see SECURITY.md). The owner is never locked out: with no password set
the desktop is open, and setting one is the owner's choice.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from pathlib import Path

SESSION_MAX_S = 12 * 3600
PBKDF2_ROUNDS = 600_000          # OWASP 2023 guidance for PBKDF2-SHA256
MIN_LENGTH = 8

_KEY = secrets.token_bytes(32)   # memory only; a restart ends all sessions
_sessions: dict[str, dict] = {}  # id -> {"created": t, "seen": t}
_mu = threading.Lock()


def _state_dir() -> Path:
    return Path(os.environ.get("MICRON_STATE_DIR") or "~/.micron").expanduser()


def _lock_file() -> Path:
    new = _state_dir() / "lock.json"
    legacy = Path("~/.alfred/lock.json").expanduser()
    if not new.exists() and legacy.exists():   # carry an existing lock across
        new.parent.mkdir(parents=True, exist_ok=True)
        new.write_text(legacy.read_text())
        os.chmod(new, 0o600)
    return new


def is_set() -> bool:
    return _lock_file().exists()


def set_password(password: str) -> None:
    if not isinstance(password, str) or len(password) < MIN_LENGTH:
        raise ValueError(f"use at least {MIN_LENGTH} characters")
    if len(password) > 1024:
        raise ValueError("that password is too long")
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, PBKDF2_ROUNDS)
    path = _lock_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump({"salt": salt.hex(), "hash": digest.hex(), "rounds": PBKDF2_ROUNDS}, f)
    os.replace(tmp, path)
    revoke_all()


def clear_password() -> None:
    _lock_file().unlink(missing_ok=True)
    Path("~/.alfred/lock.json").expanduser().unlink(missing_ok=True)
    revoke_all()


def verify(password: str) -> bool:
    if not is_set():
        return True  # no lock set -> open
    if not isinstance(password, str) or len(password) > 1024:
        return False
    try:
        rec = json.loads(_lock_file().read_text())
        salt = bytes.fromhex(rec["salt"])
        want = bytes.fromhex(rec["hash"])
        got = hashlib.pbkdf2_hmac(
            "sha256", password.encode(), salt, int(rec.get("rounds", PBKDF2_ROUNDS)))
        return hmac.compare_digest(got, want)  # constant time
    except Exception:
        return False


# ---- sessions --------------------------------------------------------------------

def _sign(sid: str) -> str:
    return hmac.new(_KEY, sid.encode(), hashlib.sha256).hexdigest()


def issue_token(now: float | None = None) -> str:
    now = time.time() if now is None else now
    sid = secrets.token_urlsafe(32)
    with _mu:
        _sessions[sid] = {"created": now, "seen": now}
    return f"{sid}.{_sign(sid)}"


def _parse(token: str | None) -> str | None:
    if not token or token.count(".") != 1:
        return None
    sid, sig = token.split(".")
    return sid if hmac.compare_digest(sig, _sign(sid)) else None


def token_valid(token: str | None, idle_limit_s: int = 0, *, touch: bool = True,
                now: float | None = None) -> bool:
    if not is_set():
        return True
    sid = _parse(token)
    if sid is None:
        return False
    now = time.time() if now is None else now
    with _mu:
        s = _sessions.get(sid)
        if s is None:
            return False
        if now - s["created"] > SESSION_MAX_S or (idle_limit_s and now - s["seen"] > idle_limit_s):
            del _sessions[sid]          # expired sessions never come back
            return False
        if touch:
            s["seen"] = now
        return True


def revoke(token: str | None) -> None:
    sid = _parse(token)
    if sid:
        with _mu:
            _sessions.pop(sid, None)


def revoke_all() -> None:
    with _mu:
        _sessions.clear()


def cookie_from(headers) -> str | None:
    raw = headers.get("Cookie", "")
    for part in raw.split(";"):
        part = part.strip()
        if part.startswith("mos_session="):
            return part[len("mos_session="):]
    return None
