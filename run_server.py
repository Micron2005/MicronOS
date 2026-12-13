#!/usr/bin/env python3
"""Micron OS server: shell, apps, files, settings, lock. A complete OS
surface with NO assistant. The default configuration hosts none; an
assistant is opt-in (configs/micron.toml) and lives in its own repository.

    python3 run_server.py                 # desktop on http://127.0.0.1:8710
    python3 run_server.py --preview       # browser preview: no native actions
    python3 tools/preview.py start        # the sandboxed preview (see README)

Standard library only, on purpose: the shell server is part of the OS's
spine, and the spine should not acquire dependencies. The HTTP server runs
in threads; Alfred lives on one asyncio loop; requests bridge across with
run_coroutine_threadsafe. Conversations are serialized with a lock because
there is one Alfred — two simultaneous conversations would interleave his
memory writes.

Endpoints:
    GET  /                    the shell
    POST /api/chat            {"message": str, "project_id": str|null}
    GET  /api/status          machines, projects, undelivered notices
    GET  /api/health          liveness for systemd
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

# Micron OS is a complete operating system WITHOUT any assistant installed.
# An assistant is a PROGRAM the owner installs: any module implementing
# assistant_api.AssistantProvider, named in configs/micron.toml. The OS
# hosts whoever that says -- Alfred is merely the reference implementation.
import os as _os, sys as _sys
try:
    import tomllib as _toml
except ImportError:      # py<3.11
    _toml = None
from pathlib import Path as _P

def _load_provider_factory():
    # MICRON_ASSISTANT_MODULE, when SET (even to ""), wins over the config
    # file: "" means "no assistant", which is how the preview guarantees a
    # clean desktop even on a machine that has Alfred cloned.
    module = _os.environ.get("MICRON_ASSISTANT_MODULE")
    path = _os.environ.get("MICRON_ASSISTANT_PATH")
    cfg_file = _P(__file__).parent / "configs" / "micron.toml"
    if module is None and _toml and cfg_file.exists():
        try:
            data = _toml.loads(cfg_file.read_text())
            module = (data.get("assistant") or {}).get("module")
            path = path or (data.get("assistant") or {}).get("path")
        except Exception:
            module = None
    if not module:
        return None, None
    if path:
        pp = str(_P(path).expanduser())
        if pp not in _sys.path:
            _sys.path.insert(0, pp)
    try:
        import importlib
        mod = importlib.import_module(module)
        return getattr(mod, "create_provider"), module
    except Exception as exc:
        print(f"assistant module {module!r} not loadable: {exc}")
        return None, None

_PROVIDER_FACTORY, _PROVIDER_MODULE = _load_provider_factory()
ASSISTANT = _PROVIDER_FACTORY is not None

import micron_lock as shell_lock
import micron_files
import micron_system
import micron_security
import micron_adblock
import micron_hardware

log = logging.getLogger("micron.server")
SHELL_DIR = Path(__file__).parent / "shell"
SHELL = SHELL_DIR / "index.html"
LOGIN_HTML = (SHELL_DIR / "login.html").read_text(encoding="utf-8") \
    if (SHELL_DIR / "login.html").exists() else "<h1>Micron OS locked</h1>"
APPS_DIR = micron_system.APPS_DIR
APPDATA_DIR = Path("~/.alfred/appdata").expanduser()
INBOX_DIR = Path("~/.alfred/inbox").expanduser()
MAX_UPLOAD_BYTES = 200 * 1024 * 1024
MAX_APPDATA_BYTES = 5 * 1024 * 1024
MIME_BY_EXT = {".html": "text/html; charset=utf-8", ".js": "text/javascript",
               ".css": "text/css", ".json": "application/json",
               ".svg": "image/svg+xml", ".png": "image/png", ".jpg": "image/jpeg"}
WALLPAPER = Path("~/.alfred/wallpaper.img").expanduser()
WALLPAPER_MIME = Path("~/.alfred/wallpaper.mime").expanduser()
MAX_WALLPAPER_BYTES = 15 * 1024 * 1024

# Chat can legitimately take minutes on CPU inference; systemd and browsers
# both need to know this is expected, not a hang.
CHAT_TIMEOUT_S = 600


class Bridge:
    """Threads (HTTP) to loop (assistant) adapter. Knows only the Assistant
    Interface; contains not one line of any particular assistant."""

    def __init__(self, provider, loop: asyncio.AbstractEventLoop) -> None:
        self.provider = provider          # None: Micron OS standalone
        self.loop = loop
        self.default_project = None
        self.assistant_error = None       # why an installed assistant isn't running

    # legacy alias used by a few endpoints
    @property
    def alfred(self):
        return self.provider

    def _run(self, coro, timeout):
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result(timeout=timeout)

    def chat(self, message: str, project_id: str | None,
             attachments: list[str] | None = None) -> str:
        if self.provider is None:
            raise RuntimeError("no assistant installed")
        return self._run(self.provider.chat(message, project_id, attachments),
                         timeout=600)

    def speech_available(self) -> set[str]:
        if self.provider is None:
            return set()
        try:
            return self._run(self.provider.speech_capabilities(), timeout=10)
        except Exception:
            return set()

    def transcribe(self, audio: bytes, fmt: str) -> str:
        if self.provider is None:
            raise ImportError("no assistant installed")
        return self._run(self.provider.transcribe(audio, fmt), timeout=120)

    def synthesize(self, text: str) -> bytes:
        if self.provider is None:
            raise RuntimeError("no assistant installed")
        return self._run(self.provider.synthesize(text), timeout=90)

    def approve_action(self, action_id: int):
        return self._run(self.provider.approve_action(action_id), timeout=300)

    def decline_action(self, action_id: int):
        return self._run(self.provider.decline_action(action_id), timeout=30)

    def status(self) -> dict:
        base = {"assistant": self.provider is not None,
                "assistant_name": getattr(self.provider, "name", None),
                "pending_actions": [], "nodes": [], "workers": [],
                "projects": [], "notices": [], "default_project": None}
        if self.assistant_error:
            base["assistant_error"] = self.assistant_error
        if self.provider is None:
            return base
        try:
            extra = self._run(self.provider.status(), timeout=15)
            base.update(extra or {})
        except Exception as exc:
            base["status_error"] = str(exc)
        return base


# ---- the desktop's own API (no assistant involved) --------------------------
# GET handlers take the query dict; POST handlers take the JSON body. Each
# returns a JSON-able dict (or (bytes, mime) for raw files) or raises; the
# handler maps exceptions to honest status codes.

_BRIDGE: "Bridge | None" = None
_SERVING = {"host": "127.0.0.1", "loopback_only": True}   # set in main()


def _security(q: dict) -> dict:
    st = micron_system.load_settings()
    return {"report": micron_security.report(
                loopback_only=_SERVING["loopback_only"], host=_SERVING["host"],
                preview=micron_system.PREVIEW, lock_set=shell_lock.is_set(),
                auto_lock_minutes=st.get("auto_lock_minutes", 10),
                adblock=micron_system.adblock_state()),
            "events": micron_security.recent(40)}


def _apps_view(_q=None) -> dict:
    has_assistant = bool(_BRIDGE and _BRIDGE.provider is not None)
    apps = [a for a in micron_system.list_apps()
            if not a.get("requires_assistant") or has_assistant]
    return {"apps": apps, "uninstalled": micron_system.list_uninstalled()}


def _setup_required() -> bool:
    """First boot: no password yet and setup never finished. An install that
    already has a password counts as set up (and is marked so)."""
    if not micron_system.first_boot_gate() or micron_system.setup_done():
        return False
    if shell_lock.is_set():
        micron_system.mark_setup_done()
        return False
    return True


def _auto_lock_s() -> int:
    try:
        return int(micron_system.load_settings().get("auto_lock_minutes", 10)) * 60
    except Exception:
        return 600


GET_ROUTES = {
    "/api/adblock": lambda q: micron_system.adblock_state(),
    "/api/security": _security,
    "/api/apps": _apps_view,
    "/api/files/list": lambda q: micron_files.list_dir(q.get("path", "")),
    "/api/files/read": lambda q: micron_files.read_file(q.get("path", "")),
    "/api/files/raw": lambda q: micron_files.raw_file(q.get("path", "")),
    "/api/files/trash": lambda q: micron_files.trash_list(),
    "/api/settings": lambda q: micron_system.load_settings(),
    "/api/system": lambda q: dict(micron_system.system_info(),
                                  assistant=bool(_BRIDGE and _BRIDGE.provider is not None)),
    "/api/projects": lambda q: {"projects": micron_system.list_projects()},
    "/api/hardware": lambda q: micron_hardware.overview(),
    "/api/wifi/networks": lambda q: micron_hardware.wifi_networks(rescan=q.get("rescan") != "0"),
    "/api/bluetooth/devices": lambda q: micron_hardware.bluetooth_devices(scan=q.get("scan") == "1"),
}

POST_ROUTES = {
    "/api/adblock": micron_system.adblock_request,
    "/api/session/ping": lambda b: {"ok": True},     # activity; auth already checked
    "/api/files/write": lambda b: micron_files.write_file(b.get("path", ""), str(b.get("text", ""))),
    "/api/files/mkdir": lambda b: micron_files.make_dir(b.get("parent", ""), b.get("name", "")),
    "/api/files/rename": lambda b: micron_files.rename(b.get("path", ""), b.get("name", "")),
    "/api/files/copy": lambda b: micron_files.copy(b.get("path", ""), b.get("dest", "")),
    "/api/files/move": lambda b: micron_files.move(b.get("path", ""), b.get("dest", "")),
    "/api/files/trash": lambda b: micron_files.trash(b.get("path", "")),
    "/api/files/restore": lambda b: micron_files.trash_restore(b.get("id", "")),
    "/api/files/open-native": lambda b: micron_system.open_with_system(
        micron_files._safe(b.get("path", ""))),
    "/api/settings": lambda b: micron_system.update_settings(b),
    "/api/apps/launch": lambda b: micron_system.launch_native(b.get("id", "")),
    "/api/apps/uninstall": lambda b: micron_system.uninstall_app(b.get("id", "")),
    "/api/apps/restore": lambda b: micron_system.restore_app(b.get("id", "")),
    "/api/system/volume": lambda b: micron_system.set_volume(b.get("volume")),
    "/api/system/volume/step": lambda b: micron_hardware.step_volume(b.get("delta")),
    "/api/system/mute": lambda b: micron_hardware.toggle_mute(),
    "/api/system/brightness": lambda b: micron_hardware.set_brightness(b.get("percent")),
    "/api/system/brightness/step": lambda b: micron_hardware.step_brightness(b.get("delta")),
    "/api/wifi/power": lambda b: micron_hardware.set_wifi_enabled(b.get("on")),
    "/api/wifi/connect": lambda b: micron_hardware.wifi_connect(b.get("ssid"), b.get("password")),
    "/api/wifi/disconnect": lambda b: micron_hardware.wifi_disconnect(),
    "/api/wifi/forget": lambda b: micron_hardware.wifi_forget(b.get("ssid")),
    "/api/bluetooth/power": lambda b: micron_hardware.set_bluetooth_powered(b.get("on")),
    "/api/bluetooth/action": lambda b: micron_hardware.bluetooth_action(b.get("action"), b.get("address")),
    "/api/projects/save": lambda b: micron_system.save_project(b),
    "/api/projects/delete": lambda b: micron_system.delete_project(b.get("name", "")),
    "/api/wallpaper/clear": lambda b: _clear_wallpaper(),
}


def _clear_wallpaper() -> dict:
    WALLPAPER.unlink(missing_ok=True)
    WALLPAPER_MIME.unlink(missing_ok=True)
    return {"cleared": True}


LOOPBACK_NAMES = {"localhost", "127.0.0.1", "::1"}

# script-src 'self' with no 'unsafe-inline': only script FILES served by this
# server ever run, so injected markup cannot carry code. Trusted Types close
# the DOM sinks (innerHTML, script.src, javascript: URLs) on top of that.
CSP = ("default-src 'self'; script-src 'self'; "
       "require-trusted-types-for 'script'; trusted-types micron; "
       "style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
       "media-src 'self' blob:; connect-src 'self'; frame-src 'self'; "
       "frame-ancestors 'self'; object-src 'none'; base-uri 'none'; form-action 'self'")
RAW_CSP = "default-src 'none'; img-src 'self' data:; style-src 'unsafe-inline'; sandbox"


class _LoginThrottle:
    """Five wrong passwords, then the door waits: 5s, 10s, 20s ... up to
    5 minutes. Slows guessing to a crawl; the owner is never locked out for
    good (a correct password after the wait always works)."""

    def __init__(self) -> None:
        self.fails, self.until = 0, 0.0
        self._lock = threading.Lock()

    def retry_after(self) -> int:
        import time as _t
        with self._lock:
            return max(0, int(self.until - _t.time() + 0.999))

    def failed(self) -> None:
        import time as _t
        with self._lock:
            self.fails += 1
            if self.fails >= 5:
                self.until = _t.time() + min(300, 5 * 2 ** (self.fails - 5))

    def reset(self) -> None:
        with self._lock:
            self.fails, self.until = 0, 0.0


_LOGIN = _LoginThrottle()


def _hostname(netloc: str) -> str:
    """'localhost:8710' / '[::1]:8710' -> 'localhost' / '::1' (lowercase)."""
    from urllib.parse import urlsplit
    try:
        return (urlsplit("//" + netloc).hostname or "").lower()
    except ValueError:
        return ""


def make_handler(bridge: Bridge, loopback_only: bool = True):
    class Handler(BaseHTTPRequestHandler):
        server_version = "MicronOS/0.1"

        # ---- cross-site defences ------------------------------------------
        # The server listens on localhost, but every web page the owner opens
        # runs in a browser on that same machine. Without these checks any
        # site could POST to /api/files/write or /api/power. Non-browser
        # clients (curl, scripts) send no Origin and are unaffected.

        def _bad_host(self) -> bool:
            """DNS rebinding: evil.example re-pointed at 127.0.0.1 arrives
            with Host: evil.example. When bound to loopback, only loopback
            names are ours."""
            if not loopback_only:
                return False
            return _hostname(self.headers.get("Host", "")) not in LOOPBACK_NAMES

        def _cross_site(self) -> bool:
            """True when the browser says this request came from another
            site. Browsers always send Origin on cross-origin POSTs; a
            sandboxed or opaque origin sends the literal 'null'."""
            origin = self.headers.get("Origin")
            if origin is not None:
                if origin == "null":
                    return True
                from urllib.parse import urlsplit
                try:
                    netloc = urlsplit(origin).netloc.lower()
                except ValueError:
                    return True
                return netloc != self.headers.get("Host", "").lower()
            site = self.headers.get("Sec-Fetch-Site")
            return site not in (None, "same-origin", "none")

        def _refuse(self) -> None:
            self._json(403, {"error": "cross-site request refused"})

        def end_headers(self) -> None:
            # Every response carries the same armour. connect-src 'self' means
            # even injected script cannot send data anywhere but this machine;
            # frame-ancestors stops other sites framing the shell (clickjacking).
            self.send_header("Content-Security-Policy", getattr(self, "_csp", None) or CSP)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Frame-Options", "SAMEORIGIN")
            self.send_header("Cross-Origin-Opener-Policy", "same-origin")
            self.send_header("Cross-Origin-Resource-Policy", "same-origin")
            self.send_header("Permissions-Policy", "camera=(), geolocation=(), microphone=(self)")
            super().end_headers()

        def _send(self, code: int, body: bytes, ctype: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, code: int, payload: dict) -> None:
            self._send(code, json.dumps(payload).encode(), "application/json")

        def _authed(self, touch: bool = True) -> bool:
            return shell_lock.token_valid(shell_lock.cookie_from(self.headers),
                                          _auto_lock_s(), touch=touch)

        def _other_user(self) -> bool:
            """127.0.0.1 is shared by every account on the computer. On Linux
            the kernel says which account owns the client socket; anyone but
            the owner is refused. If the owner cannot be found, refuse too."""
            if not (loopback_only and micron_security.peer_check_applies()):
                return False
            uid = micron_security.peer_uid(self.client_address[1],
                                           self.server.server_address[1])
            if uid == _os.getuid():
                return False
            micron_security.log_event("refused", "another account tried to connect",
                                      uid=uid if uid is not None else "unknown", path=self.path)
            return True

        def _gate(self) -> bool:
            """The checks every request passes first. True = refused."""
            if self._other_user():
                self._json(403, {"error": "only the owner's account may connect"}); return True
            if self._bad_host():
                micron_security.log_event("refused", "unknown Host header (DNS rebinding?)",
                                          host=self.headers.get("Host", ""), path=self.path)
                self._refuse(); return True
            return False

        def _error(self, exc: Exception) -> None:
            """Map an OS-level failure to an honest HTTP status."""
            if isinstance(exc, FileExistsError):
                code = 409
            elif isinstance(exc, (FileNotFoundError, NotADirectoryError)):
                code = 404
            elif isinstance(exc, PermissionError):
                code = 409          # e.g. "needs the Linux session"
            elif isinstance(exc, (ValueError, IsADirectoryError, TypeError, KeyError)):
                code = 400
            else:
                log.exception("request failed")
                code = 500
            self._json(code, {"error": str(exc) or type(exc).__name__})

        def _body(self) -> dict:
            length = int(self.headers.get("Content-Length", "0") or 0)
            if length > 2 * 1024 * 1024:
                raise ValueError("request too large")
            data = json.loads(self.rfile.read(length) or b"{}")
            if not isinstance(data, dict):
                raise ValueError("expected a JSON object")
            return data

        def do_GET(self) -> None:  # noqa: N802 (stdlib naming)
            self._csp = None
            if self._gate():
                return
            if self.path == "/api/session":
                self._json(200, {"setup": _setup_required(),
                                 "required": micron_system.first_boot_gate(),
                                 "locked": shell_lock.is_set(),
                                 "authed": shell_lock.is_set() and self._authed(touch=False),
                                 "idle_s": _auto_lock_s()})
                return
            if self.path == "/api/health":
                self._json(200, {"ok": True, "locked": shell_lock.is_set()})
                return
            if _setup_required():
                # First boot: only the "create your password" screen exists.
                if self.path in {"/", "/index.html"}:
                    self._send(200, (SHELL_DIR / "setup.html").read_bytes(), "text/html; charset=utf-8")
                elif self.path in {"/shell/setup.js", "/shell/micron-app.css"}:
                    f = SHELL_DIR / self.path.removeprefix("/shell/")
                    self._send(200, f.read_bytes(),
                               MIME_BY_EXT.get(f.suffix, "application/octet-stream"))
                else:
                    self._json(403, {"error": "setup", "detail": "create a password first"})
                return
            if shell_lock.is_set() and not self._authed():
                if self.path in {"/", "/index.html"}:
                    self._send(200, LOGIN_HTML.encode(), "text/html; charset=utf-8")
                elif self.path in {"/shell/login.js", "/shell/micron-app.css"}:
                    f = SHELL_DIR / self.path.removeprefix("/shell/")
                    self._send(200, f.read_bytes(),
                               MIME_BY_EXT.get(f.suffix, "application/octet-stream"))
                else:
                    self._json(401, {"error": "locked"})
                return
            if self.path in {"/", "/index.html"}:
                if SHELL.exists():
                    self._send(200, SHELL.read_bytes(), "text/html; charset=utf-8")
                else:
                    self._send(200, b"Micron OS shell missing; API is up.", "text/plain")
            elif self.path == "/api/status":
                try:
                    self._json(200, bridge.status())
                except Exception as exc:
                    self._json(500, {"error": str(exc)})
            elif self.path.split("?")[0] in GET_ROUTES:
                import urllib.parse as _up
                q = {k: v[0] for k, v in _up.parse_qs(_up.urlparse(self.path).query).items()}
                try:
                    result = GET_ROUTES[self.path.split("?")[0]](q)
                except Exception as exc:
                    self._error(exc); return
                if isinstance(result, tuple):          # (bytes, mime): raw file
                    # A user file is data, never code: an SVG or HTML file
                    # opened directly runs in a sandbox with no script.
                    self._csp = RAW_CSP
                    self._send(200, result[0], result[1])
                else:
                    self._json(200, result)
            elif self.path.startswith("/shell/"):
                # Shared look for apps (micron-app.css / .js), jailed to shell/.
                rel = self.path.split("?")[0].removeprefix("/shell/")
                target = (SHELL_DIR / rel).resolve()
                try:
                    target.relative_to(SHELL_DIR.resolve())
                except ValueError:
                    self._json(404, {"error": "no such file"}); return
                if not target.is_file():
                    self._json(404, {"error": "no such file"}); return
                mime = MIME_BY_EXT.get(target.suffix.lower(), "application/octet-stream")
                self._send(200, target.read_bytes(), mime)
            elif self.path.startswith("/apps/"):
                # Static serving, jailed to the apps directory.
                raw = self.path.split("?")[0].removeprefix("/apps/")
                rel = raw.rstrip("/") or ""
                target = (APPS_DIR / rel).resolve()
                if target.is_dir():
                    target = target / "index.html"
                try:
                    target.relative_to(APPS_DIR.resolve())  # traversal jail
                except ValueError:
                    self._json(404, {"error": "no such app"})
                    return
                if not target.is_file():
                    self._json(404, {"error": "no such app file"})
                    return
                mime = MIME_BY_EXT.get(target.suffix.lower(), "application/octet-stream")
                self._send(200, target.read_bytes(), mime)
            elif self.path.startswith("/api/appdata/"):
                app_id = self.path.split("?")[0].removeprefix("/api/appdata/").strip("/")
                store = (APPDATA_DIR / f"{app_id}.json").resolve()
                if not app_id or "/" in app_id or not str(store).startswith(str(APPDATA_DIR.resolve())):
                    self._json(400, {"error": "bad app id"})
                    return
                if store.exists():
                    self._send(200, store.read_bytes(), "application/json")
                else:
                    self._json(200, {})
            elif self.path.startswith("/wallpaper"):
                if WALLPAPER.exists():
                    mime = (WALLPAPER_MIME.read_text().strip()
                            if WALLPAPER_MIME.exists() else "image/jpeg")
                    self._send(200, WALLPAPER.read_bytes(), mime)
                else:
                    self._send(204, b"", "text/plain")    # none set: plain graphite
            elif self.path == "/api/health":
                self._json(200, {"ok": True})
            else:
                self._json(404, {"error": "no such path"})

        def do_POST(self) -> None:  # noqa: N802
            import re as _re
            if self._gate():
                return
            if self._cross_site():
                micron_security.log_event("refused", "request from another website",
                                          origin=self.headers.get("Origin", "?"), path=self.path)
                self._refuse(); return
            if self.path == "/api/setup":
                # First boot: the owner creates the password. Works exactly
                # once; afterwards the password is changed in Settings, which
                # needs the current one.
                if not _setup_required():
                    self._json(409, {"error": "setup is already done"}); return
                try:
                    body = self._body()
                    pw = body.get("password", "")
                    if not isinstance(pw, str) or pw != body.get("confirm"):
                        self._json(400, {"error": "the two passwords do not match"}); return
                    minutes = body.get("auto_lock_minutes", 10)
                    shell_lock.set_password(pw)       # 8-1024 characters, or ValueError
                    try:
                        micron_system.update_settings({"auto_lock_minutes": minutes})
                    except ValueError:
                        pass                          # keep the default (10 minutes)
                    micron_system.mark_setup_done()
                    micron_security.log_event("setup-complete", "password created on first boot")
                    out = json.dumps({"ok": True}).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Set-Cookie", f"mos_session={shell_lock.issue_token()}; "
                                     "HttpOnly; SameSite=Strict; Path=/")
                    self.send_header("Content-Length", str(len(out)))
                    self.end_headers(); self.wfile.write(out)
                except ValueError as exc:
                    self._json(400, {"error": str(exc)})
                except Exception as exc:
                    self._json(500, {"error": str(exc)})
                return
            if _setup_required():
                self._json(403, {"error": "setup", "detail": "create a password first"}); return
            if self.path == "/api/login":
                try:
                    wait = _LOGIN.retry_after()
                    if wait:
                        micron_security.log_event("login-throttled", f"wait {wait}s")
                        self._json(429, {"error": f"too many wrong passwords; try again in {wait}s",
                                         "retry_after": wait}); return
                    length = int(self.headers.get("Content-Length", "0"))
                    body = json.loads(self.rfile.read(length) or b"{}")
                    if not shell_lock.verify(body.get("password", "")):
                        _LOGIN.failed()
                        micron_security.log_event("login-failed", "wrong password")
                        self._json(401, {"error": "wrong password"}); return
                    _LOGIN.reset()
                    micron_security.log_event("unlocked", "correct password")
                    if True:
                        token = shell_lock.issue_token()
                        self.send_response(200)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Set-Cookie",
                            f"mos_session={token}; HttpOnly; SameSite=Strict; Path=/")
                        out = json.dumps({"ok": True}).encode()
                        self.send_header("Content-Length", str(len(out)))
                        self.end_headers(); self.wfile.write(out)
                except Exception as exc:
                    self._json(500, {"error": str(exc)})
                return
            if self.path == "/api/logout":
                shell_lock.revoke(shell_lock.cookie_from(self.headers))   # really ends it
                if shell_lock.is_set():
                    micron_security.log_event("locked", "lock requested")
                self.send_response(200)
                self.send_header("Set-Cookie",
                    "mos_session=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0")
                self.send_header("Content-Length", "0"); self.end_headers()
                return
            if self.path == "/api/setlock":
                # Changing or removing the lock needs the CURRENT password, so
                # someone at an unlocked screen cannot take the lock off.
                if shell_lock.is_set() and not self._authed():
                    self._json(401, {"error": "locked"}); return
                try:
                    body = self._body()
                    pw = body.get("password", "")
                    if shell_lock.is_set():
                        wait = _LOGIN.retry_after()
                        if wait:
                            self._json(429, {"error": f"too many wrong passwords; try again in {wait}s",
                                             "retry_after": wait}); return
                        if not shell_lock.verify(body.get("current", "")):
                            _LOGIN.failed()
                            micron_security.log_event("lock-change-refused", "wrong current password")
                            self._json(403, {"error": "the current password is wrong"}); return
                        _LOGIN.reset()
                    if pw == "" and micron_system.first_boot_gate():
                        self._json(409, {"error": "Micron OS always keeps a password; "
                                                  "you can change it but not remove it"}); return
                    if pw == "":
                        shell_lock.clear_password()
                        micron_security.log_event("lock-removed", "")
                        self._json(200, {"ok": True, "locked": False}); return
                    was = shell_lock.is_set()
                    shell_lock.set_password(pw)           # also ends every session
                    micron_security.log_event("lock-changed" if was else "lock-set", "")
                    out = json.dumps({"ok": True, "locked": True}).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Set-Cookie", f"mos_session={shell_lock.issue_token()}; "
                                     "HttpOnly; SameSite=Strict; Path=/")
                    self.send_header("Content-Length", str(len(out)))
                    self.end_headers(); self.wfile.write(out)
                except ValueError as exc:
                    self._json(400, {"error": str(exc)})
                except Exception as exc:
                    self._json(500, {"error": str(exc)})
                return
            if shell_lock.is_set() and not self._authed():
                self._json(401, {"error": "locked"}); return
            if self.path in POST_ROUTES:
                try:
                    self._json(200, POST_ROUTES[self.path](self._body()))
                except json.JSONDecodeError:
                    self._json(400, {"error": "expected JSON"})
                except Exception as exc:
                    self._error(exc)
                return
            if self.path == "/api/upload":
                # Raw bytes + X-Filename header: no multipart parsing.
                # Files land in the inbox; chat only accepts attachment
                # paths from inside that inbox.
                try:
                    import re as _re2, time as _time
                    length = int(self.headers.get("Content-Length", "0"))
                    if length <= 0 or length > MAX_UPLOAD_BYTES:
                        self._json(400, {"error": "file must be under 200MB"})
                        return
                    name = _re2.sub(r"[^A-Za-z0-9._-]", "_",
                                    self.headers.get("X-Filename", "upload.bin"))[-80:]
                    INBOX_DIR.mkdir(parents=True, exist_ok=True)
                    dest = INBOX_DIR / f"{int(_time.time())}_{name}"
                    with open(dest, "wb") as fh:
                        remaining = length
                        while remaining > 0:
                            chunk = self.rfile.read(min(1 << 20, remaining))
                            if not chunk:
                                break
                            fh.write(chunk); remaining -= len(chunk)
                    self._json(200, {"path": str(dest), "name": name})
                except Exception as exc:
                    self._json(500, {"error": str(exc)})
                return
            if self.path == "/api/tts":
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    body = json.loads(self.rfile.read(length) or b"{}")
                    text = (body.get("text") or "").strip()[:2500]
                    if not text:
                        self._json(400, {"error": "no text"}); return
                    self._send(200, bridge.synthesize(text), "audio/wav")
                except RuntimeError as exc:
                    self._json(503, {"error": str(exc),
                        "hint": "install piper on the core, or bring the Pi online "
                                "with speech.synthesize"})
                except Exception as exc:
                    self._json(500, {"error": str(exc)})
                return
            if self.path == "/api/stt":
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    if length <= 0 or length > 30 * 1024 * 1024:
                        self._json(400, {"error": "audio must be under 30MB"}); return
                    fmt = "webm" if "webm" in self.headers.get("Content-Type", "") else "ogg"
                    text = bridge.transcribe(self.rfile.read(length), fmt)
                    self._json(200, {"text": text})
                except ImportError:
                    self._json(503, {"error": "no ears anywhere in the household",
                        "hint": "install faster-whisper on the core, or bring the "
                                "Pi online with speech.transcribe"})
                except Exception as exc:
                    self._json(500, {"error": str(exc)})
                return
            m = _re.match(r"^/api/actions/(\d+)/(approve|decline)$", self.path)
            if m:
                action_id, verb = int(m.group(1)), m.group(2)
                try:
                    if verb == "approve":
                        future = asyncio.run_coroutine_threadsafe(
                            bridge.provider.approve_action(action_id), bridge.loop)
                        self._json(200, {"result": future.result(timeout=CHAT_TIMEOUT_S)})
                    else:
                        self._json(200, {"result": bridge.decline_action(action_id)})
                except Exception as exc:
                    self._json(500, {"error": str(exc)})
                return
            if self.path.startswith("/api/appdata/"):
                app_id = self.path.removeprefix("/api/appdata/").strip("/")
                if not app_id or "/" in app_id:
                    self._json(400, {"error": "bad app id"})
                    return
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    if length > MAX_APPDATA_BYTES:
                        self._json(400, {"error": "app data over 5MB"})
                        return
                    body = self.rfile.read(length)
                    json.loads(body)  # must be valid JSON; apps store state, not blobs
                    APPDATA_DIR.mkdir(parents=True, exist_ok=True)
                    (APPDATA_DIR / f"{app_id}.json").write_bytes(body)
                    self._json(200, {"ok": True})
                except json.JSONDecodeError:
                    self._json(400, {"error": "app data must be JSON"})
                except Exception as exc:
                    self._json(500, {"error": str(exc)})
                return
            if self.path == "/api/wallpaper":
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    if length <= 0 or length > MAX_WALLPAPER_BYTES:
                        self._json(400, {"error": "wallpaper must be under 15MB"})
                        return
                    mime = self.headers.get("Content-Type", "image/jpeg")
                    if not mime.startswith("image/"):
                        self._json(400, {"error": "wallpaper must be an image"})
                        return
                    WALLPAPER.parent.mkdir(parents=True, exist_ok=True)
                    WALLPAPER.write_bytes(self.rfile.read(length))
                    WALLPAPER_MIME.write_text(mime)
                    self._json(200, {"ok": True})
                except Exception as exc:
                    self._json(500, {"error": str(exc)})
                return
            if self.path == "/api/power":
                # Restart and shut down go through logind; a polkit rule from
                # the core install role allows exactly power-off and reboot
                # for the owner, so the service needs no sudo at all (and can
                # run with NoNewPrivileges). The result is checked: if the
                # system says no, the shell says no.
                import subprocess as _sp, shutil as _sh, os as _os
                power = micron_system.power_state()
                if not power["available"]:
                    # The preview must never shut down or log out the host.
                    self._json(409, {"error": power["reason"]}); return
                try:
                    act = self._body().get("action")
                    cmds = {"shutdown": ["systemctl", "--no-ask-password", "poweroff"],
                            "restart": ["systemctl", "--no-ask-password", "reboot"],
                            "logout": ["loginctl", "terminate-user", _os.environ.get("USER", "")]}
                    if act not in cmds:
                        self._json(400, {"error": "unknown power action"}); return
                    if not _sh.which(cmds[act][0]):
                        self._json(409, {"error": f"{cmds[act][0]} not found"}); return
                    r = _sp.run(cmds[act], capture_output=True, text=True, timeout=15)
                    if r.returncode != 0:
                        self._json(409, {"error": (r.stderr or r.stdout).strip()[:300]
                                         or f"{act} was refused by the system",
                                         "hint": "the core install role adds the polkit rule "
                                                 "that allows restart and shut down"}); return
                    micron_security.log_event("power", act)
                    self._json(200, {"ok": True, "requested": act})
                except _sp.TimeoutExpired:
                    self._json(504, {"error": f"{act} did not answer in 15 seconds"})
                except Exception as exc:
                    self._json(500, {"error": str(exc)})
                return
            if self.path == "/api/terminal/open":
                # legacy route; the Terminal app now launches via /api/apps/launch
                import shutil as _sh, subprocess as _sp
                if not micron_system.is_linux_session():
                    self._json(409, {"error": micron_system.native_reason()}); return
                term = next((t for t in ("gnome-terminal","konsole","xterm","x-terminal-emulator")
                             if _sh.which(t)), None)
                if not term:
                    self._json(500, {"error": "no terminal emulator found"}); return
                try:
                    _sp.Popen([term]); self._json(200, {"ok": True})
                except Exception as exc:
                    self._json(500, {"error": str(exc)})
                return
            if self.path == "/api/assistant/open":
                # Open the assistant in a real terminal. The OS knows only
                # the configured module's home; it launches the standard
                # entrypoint there. A real GUI comes later, deliberately.
                if bridge.provider is None:
                    self._json(503, {"error": "no assistant installed",
                        "hint": "install one, e.g. Alfred, then open it"}); return
                import shutil as _sh, subprocess as _sp, os as _os
                home = _os.environ.get("MICRON_ASSISTANT_PATH") or str(Path.home() / "Alfred")
                runner = Path(home) / "run_core.py"
                term = next((t for t in ("gnome-terminal","konsole","xterm","x-terminal-emulator")
                             if _sh.which(t)), None)
                if not runner.exists():
                    self._json(500, {"error": "assistant entrypoint not found",
                        "hint": f"expected {runner}"}); return
                if not term:
                    self._json(500, {"error": "no terminal emulator found",
                        "hint": f"open a terminal and run: python3 {runner}"}); return
                try:
                    if term == "gnome-terminal":
                        _sp.Popen([term, "--", "python3", str(runner)])
                    else:
                        _sp.Popen([term, "-e", f"python3 {runner}"])
                    self._json(200, {"ok": True})
                except Exception as exc:
                    self._json(500, {"error": str(exc),
                        "hint": f"open a terminal and run: python3 {runner}"})
                return
            if self.path != "/api/chat":
                self._json(404, {"error": "no such path"})
                return
            if bridge.provider is None:
                self._json(503, {"error": "no assistant installed",
                    "hint": "install one; Alfred: github.com/Micron2005/Alfred"})
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                payload = json.loads(self.rfile.read(length) or b"{}")
                message = (payload.get("message") or "").strip()
                if not message:
                    self._json(400, {"error": "message is empty"})
                    return
                attachments = []
                for raw in (payload.get("attachments") or [])[:4]:
                    resolved = Path(str(raw)).resolve()
                    try:
                        resolved.relative_to(INBOX_DIR.resolve())
                        if resolved.is_file():
                            attachments.append(str(resolved))
                    except ValueError:
                        pass  # only inbox files may be attached
                reply = bridge.chat(message, payload.get("project_id"),
                                    attachments or None)
                self._json(200, {"reply": reply})
            except Exception as exc:
                log.exception("chat failed")
                self._json(500, {"error": str(exc)})

        def log_message(self, fmt: str, *args) -> None:
            log.debug("http: " + fmt, *args)

    return Handler


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=None, help="(legacy; unused)")
    ap.add_argument("--port", type=int, default=8710)
    ap.add_argument("--host", default="127.0.0.1",
                    help="0.0.0.0 to reach the shell from other machines (opt-in)")
    ap.add_argument("--project", default=None, help="default project id for the shell")
    ap.add_argument("--preview", action="store_true",
                    help="browser preview: never touch the host's power, sound or programs")
    args = ap.parse_args()

    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(name)-16s %(levelname)-7s %(message)s"
    )
    if args.preview or _os.environ.get("MICRON_PREVIEW") == "1":
        micron_system.PREVIEW = True
        if _hostname(args.host) not in LOOPBACK_NAMES:
            raise SystemExit("the preview only binds to this machine (127.0.0.1)")
        log.info("PREVIEW mode: native controls disabled; files jailed to %s",
                 micron_files.JAIL)

    provider = None
    assistant_error = None
    if ASSISTANT:
        # The assistant is a guest. If it cannot start (its bus is down, its
        # model is missing, its code raises), the house still opens: log
        # why, and run standalone rather than taking the OS down with it.
        try:
            provider = _PROVIDER_FACTORY(asyncio.get_running_loop())
            await provider.start()
        except Exception as exc:
            assistant_error = f"{type(exc).__name__}: {exc}"
            log.error("assistant %s failed to start; running standalone: %s",
                      _PROVIDER_MODULE, assistant_error)
            if provider is not None:
                try:
                    await provider.stop()
                except Exception:
                    pass
            provider = None
    bridge = Bridge(provider, asyncio.get_running_loop())
    bridge.assistant_error = assistant_error
    global _BRIDGE
    _BRIDGE = bridge
    if provider is not None:
        bridge.default_project = args.project or getattr(provider, "default_project", None)
        log.info("assistant present: %s (%s)", getattr(provider, "name", "?"), _PROVIDER_MODULE)
    elif not ASSISTANT:
        log.info("no assistant installed; Micron OS running standalone")

    background = []   # providers own their background tasks now

    loopback_only = _hostname(args.host) in LOOPBACK_NAMES
    _SERVING.update(host=args.host, loopback_only=loopback_only)
    httpd = ThreadingHTTPServer((args.host, args.port),
                                make_handler(bridge, loopback_only))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    log.info("Micron OS shell at http://%s:%d", args.host, args.port)

    try:
        await asyncio.Event().wait()  # run until systemd or Ctrl-C says stop
    except (KeyboardInterrupt, asyncio.CancelledError):
        pass
    finally:
        httpd.shutdown()
        for task in background:
            task.cancel()
        if provider is not None:
            await provider.stop()


if __name__ == "__main__":
    asyncio.run(main())
