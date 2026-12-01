"""Files moved aside by deletions that arrived from other devices."""
import shutil

from . import stamped


def list_entries(paths) -> list:
    return stamped.list_entries(paths.trash_dir)


def restore(paths, key: str, at=None):
    from .sync import build_engine
    entry = stamped.find(list_entries(paths), key, at)
    local = build_engine(paths).key_to_path(key)
    if local is None:
        raise RuntimeError(f"cannot map {key} to a local file on this device")
    if local.exists():
        raise RuntimeError(f"{local} already exists; move or delete it first")
    local.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(entry.path), str(local))
    return local


def purge(paths, older_than_days=None, now=None) -> int:
    return stamped.purge(paths.trash_dir, older_than_days, now)
