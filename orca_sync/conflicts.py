"""Review, diff, restore and clear saved conflict copies."""
import difflib
import shutil
import time
from pathlib import Path

from . import stamped


def list_entries(paths) -> list:
    return stamped.list_entries(paths.conflicts)


def _local_path(paths, key: str) -> Path:
    from .sync import build_engine
    local = build_engine(paths).key_to_path(key)
    if local is None:
        raise RuntimeError(f"cannot map {key} to a local file on this device")
    return local


def differs(paths, entry) -> bool:
    try:
        local = _local_path(paths, entry.key)
    except RuntimeError:
        return True
    return not local.is_file() or local.read_bytes() != entry.path.read_bytes()


def diff(paths, key: str, at=None) -> str:
    entry = stamped.find(list_entries(paths), key, at)
    local = _local_path(paths, key)
    saved = entry.path.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
    current = (local.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
               if local.is_file() else [])
    return "".join(difflib.unified_diff(saved, current, fromfile=f"conflict {entry.stamp}",
                                        tofile="local (current)"))


def restore(paths, key: str, at=None, now=None) -> Path:
    entry = stamped.find(list_entries(paths), key, at)
    local = _local_path(paths, key)
    now = time.time() if now is None else now
    if local.is_file():
        backup = (paths.conflicts / (time.strftime(stamped.STAMP_FORMAT, time.localtime(now))
                                     + "-before-restore") / key)
        backup.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(local, backup)
    local.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(entry.path, local)
    return local


def clear(paths, older_than_days=None, now=None) -> int:
    return stamped.purge(paths.conflicts, older_than_days, now)
