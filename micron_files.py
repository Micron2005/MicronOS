"""Micron OS file access for Files, Editor and the shell.

OS-level, no assistant involved. Every path is relative to a jail root
(default: the owner's home; MICRON_FILES_ROOT overrides it, which is how the
preview points Files at a disposable sample workspace). Escapes are refused.

Deleting never destroys: "Move to Trash" uses the freedesktop.org Trash
layout (Trash/files + Trash/info/*.trashinfo), the same one GNOME Files and
KDE Dolphin use, so anything trashed here can be restored here or there.
There is deliberately no permanent-delete call in this module.
"""

from __future__ import annotations

import mimetypes
import os
import shutil
import time
from pathlib import Path
from urllib.parse import quote, unquote

JAIL = Path(os.environ.get("MICRON_FILES_ROOT", str(Path.home()))).resolve()


def _trash_root() -> Path:
    override = os.environ.get("MICRON_TRASH_DIR")
    if override:
        return Path(override).resolve()
    data = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return (Path(data) / "Trash").resolve()


TEXT_EXT = {".txt", ".md", ".py", ".js", ".json", ".toml", ".yaml", ".yml", ".csv",
            ".html", ".css", ".sh", ".ini", ".cfg", ".log", ".xml", ".c", ".h",
            ".cpp", ".rs", ".go", ".ts", ".service", ".conf"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".bmp"}


def _safe(rel: str) -> Path:
    """Resolve a workspace-relative path, refusing escapes AND hidden paths.

    Hidden folders are where a Linux home keeps its secrets and its
    autostart hooks: ~/.ssh (keys), ~/.gnupg, ~/.config (app tokens,
    autostart), ~/.bashrc / ~/.profile (code that runs at login), ~/.alfred
    and ~/.micron (this OS's own lock and state). A web shell that can read
    or write them is one bug away from a stolen key or a persistent
    backdoor, so Files and Editor simply cannot reach them. Edit dotfiles
    from the Terminal, where you are deliberately at the controls."""
    rel = (rel or "").replace("\\", "/").lstrip("/")
    parts = [x for x in rel.split("/") if x not in ("", ".")]
    if any(x.startswith(".") for x in parts):
        raise PermissionError("hidden files and folders are off limits to Files")
    p = (JAIL / "/".join(parts)).resolve() if parts else JAIL
    rp = p.relative_to(JAIL)             # raises ValueError on escape (symlinks too)
    if any(x.startswith(".") for x in rp.parts):
        raise PermissionError("hidden files and folders are off limits to Files")
    return p


def _rel(p: Path) -> str:
    r = p.resolve().relative_to(JAIL).as_posix()
    return "" if r == "." else r


def _check_name(name: str) -> str:
    name = (name or "").strip()
    if (not name or name in {".", ".."} or "/" in name or "\\" in name
            or "\0" in name or len(name) > 255):
        raise ValueError("not a valid file name")
    if name.startswith("."):
        raise PermissionError("names starting with a dot make hidden files; not allowed here")
    return name


def kind_of(p: Path) -> str:
    if p.is_dir():
        return "folder"
    ext = p.suffix.lower()
    if ext in IMAGE_EXT:
        return "image"
    if ext in TEXT_EXT or not ext:
        return "text"
    return "file"


def _entry(child: Path) -> dict:
    st = child.stat()
    return {"name": child.name, "dir": child.is_dir(),
            "size": st.st_size if child.is_file() else None,
            "modified": int(st.st_mtime), "kind": kind_of(child)}


def list_dir(rel: str = "") -> dict:
    d = _safe(rel)
    if not d.is_dir():
        raise NotADirectoryError(rel)
    entries = []
    for child in sorted(d.iterdir(), key=lambda c: (not c.is_dir(), c.name.lower())):
        if child.name.startswith("."):
            continue                     # never listed, never reachable (see _safe)
        try:
            child.resolve().relative_to(JAIL)
        except (ValueError, OSError):
            continue                     # a symlink pointing out of the workspace
        try:
            entries.append(_entry(child))
        except OSError:
            continue
    return {"path": _rel(d), "root_name": JAIL.name, "entries": entries}


def read_file(rel: str, max_bytes: int = 2_000_000) -> dict:
    f = _safe(rel)
    if not f.is_file():
        raise FileNotFoundError(rel)
    with open(f, "rb") as fh:
        raw = fh.read(max_bytes + 1)
    truncated = len(raw) > max_bytes
    raw = raw[:max_bytes]
    try:
        return {"path": _rel(f), "text": raw.decode("utf-8"), "binary": False,
                "truncated": truncated}
    except UnicodeDecodeError:
        return {"path": _rel(f), "text": "", "binary": True, "truncated": truncated}


def raw_file(rel: str, max_bytes: int = 50 * 1024 * 1024) -> tuple[bytes, str]:
    f = _safe(rel)
    if not f.is_file():
        raise FileNotFoundError(rel)
    if f.stat().st_size > max_bytes:
        raise ValueError("file too large to preview")
    mime = mimetypes.guess_type(f.name)[0] or "application/octet-stream"
    return f.read_bytes(), mime


def write_file(rel: str, text: str) -> dict:
    f = _safe(rel)
    if f == JAIL or f.is_dir():
        raise IsADirectoryError(rel)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(text, encoding="utf-8")
    return {"path": _rel(f), "bytes": len(text.encode("utf-8"))}


def make_dir(parent: str, name: str) -> dict:
    d = _safe(parent)
    target = d / _check_name(name)
    if target.exists():
        raise FileExistsError(f"{name} already exists")
    target.mkdir()
    return {"path": _rel(target)}


def rename(rel: str, new_name: str) -> dict:
    src = _safe(rel)
    if src == JAIL or not src.exists():
        raise FileNotFoundError(rel)
    dest = src.parent / _check_name(new_name)
    if dest.exists():
        raise FileExistsError(f"{new_name} already exists here")
    src.rename(dest)
    return {"path": _rel(dest)}


def _free_name(folder: Path, name: str, tag: str = "copy") -> Path:
    cand = folder / name
    if not cand.exists():
        return cand
    stem, ext = (name, "") if (folder / name).is_dir() else (Path(name).stem, Path(name).suffix)
    for i in range(1, 1000):
        label = f" ({tag})" if i == 1 else f" ({tag} {i})"
        cand = folder / f"{stem}{label}{ext}"
        if not cand.exists():
            return cand
    raise FileExistsError("too many copies")


def _into_itself(src: Path, dest_dir: Path) -> bool:
    return src.is_dir() and (dest_dir == src or src in dest_dir.parents)


def copy(rel: str, dest_dir: str) -> dict:
    src, dd = _safe(rel), _safe(dest_dir)
    if src == JAIL or not src.exists():
        raise FileNotFoundError(rel)
    if not dd.is_dir():
        raise NotADirectoryError(dest_dir)
    if _into_itself(src, dd):
        raise ValueError("cannot copy a folder into itself")
    dest = _free_name(dd, src.name)
    if src.is_dir():
        shutil.copytree(src, dest)
    else:
        shutil.copy2(src, dest)
    return {"path": _rel(dest)}


def move(rel: str, dest_dir: str) -> dict:
    src, dd = _safe(rel), _safe(dest_dir)
    if src == JAIL or not src.exists():
        raise FileNotFoundError(rel)
    if not dd.is_dir():
        raise NotADirectoryError(dest_dir)
    if src.parent == dd:
        return {"path": _rel(src)}                 # already there
    if _into_itself(src, dd):
        raise ValueError("cannot move a folder into itself")
    dest = dd / src.name
    if dest.exists():
        raise FileExistsError(f"{src.name} already exists in the destination")
    shutil.move(str(src), str(dest))
    return {"path": _rel(dest)}


# ---- Trash (freedesktop.org spec) ------------------------------------------

def trash(rel: str) -> dict:
    src = _safe(rel)
    if src == JAIL or not src.exists():
        raise FileNotFoundError(rel)
    root = _trash_root()
    if src == root or root in src.parents:
        raise ValueError("already in the Trash")
    files, info = root / "files", root / "info"
    files.mkdir(parents=True, exist_ok=True)
    info.mkdir(parents=True, exist_ok=True)
    name = src.name
    n = 1
    while (files / name).exists() or (info / f"{name}.trashinfo").exists():
        n += 1
        name = f"{src.stem}.{n}{src.suffix}"
    (info / f"{name}.trashinfo").write_text(
        "[Trash Info]\n"
        f"Path={quote(src.as_posix())}\n"
        f"DeletionDate={time.strftime('%Y-%m-%dT%H:%M:%S')}\n", encoding="utf-8")
    shutil.move(str(src), str(files / name))
    return {"trashed": rel, "id": name}


def _read_info(p: Path) -> dict | None:
    try:
        lines = p.read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    out = {}
    for line in lines:
        if "=" in line:
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip()
    return out if "Path" in out else None


def trash_list() -> dict:
    root = _trash_root()
    items = []
    info_dir = root / "info"
    if info_dir.is_dir():
        for p in sorted(info_dir.glob("*.trashinfo"), key=lambda q: q.stat().st_mtime, reverse=True):
            meta = _read_info(p)
            item_id = p.name[: -len(".trashinfo")]
            stored = root / "files" / item_id
            if not meta or not stored.exists():
                continue
            original = Path(unquote(meta["Path"]))
            try:
                orig_rel = original.resolve().relative_to(JAIL).as_posix()
            except ValueError:
                orig_rel = None        # trashed from outside this workspace
            items.append({"id": item_id, "name": original.name, "original": orig_rel,
                          "deleted": meta.get("DeletionDate", ""),
                          "dir": stored.is_dir()})
    return {"items": items}


def trash_restore(item_id: str) -> dict:
    item_id = _check_name(item_id)
    root = _trash_root()
    info = root / "info" / f"{item_id}.trashinfo"
    stored = root / "files" / item_id
    meta = _read_info(info)
    if not meta or not stored.exists():
        raise FileNotFoundError("not in the Trash")
    original = Path(unquote(meta["Path"])).resolve()
    try:
        orig_rel = original.relative_to(JAIL)
    except ValueError:
        raise PermissionError("that item came from outside this workspace") from None
    if any(x.startswith(".") for x in orig_rel.parts):
        raise PermissionError("that item belongs to a hidden folder; restore it from the Terminal")
    original.parent.mkdir(parents=True, exist_ok=True)
    dest = _free_name(original.parent, original.name, tag="restored")
    shutil.move(str(stored), str(dest))
    info.unlink(missing_ok=True)
    return {"path": _rel(dest)}
