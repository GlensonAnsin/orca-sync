"""Timestamped entry store: <root>/<YYYYmmdd-HHMMSS[-suffix]>/<key>. Shared by conflicts and trash."""
import shutil
import time
from dataclasses import dataclass
from pathlib import Path

STAMP_FORMAT = "%Y%m%d-%H%M%S"


@dataclass
class Entry:
    stamp: str
    key: str
    path: Path


def _parse(stamp: str):
    try:
        return time.mktime(time.strptime(stamp[:15], STAMP_FORMAT))
    except ValueError:
        return None


def list_entries(root) -> list:
    root = Path(root)
    out = []
    if not root.is_dir():
        return out
    for sd in sorted((d for d in root.iterdir() if d.is_dir()), key=lambda d: d.name, reverse=True):
        for f in sorted(p for p in sd.rglob("*") if p.is_file()):
            out.append(Entry(sd.name, f.relative_to(sd).as_posix(), f))
    return out


def find(entries, key: str, at=None) -> Entry:
    for e in entries:
        if e.key == key and (at is None or e.stamp == at):
            return e
    raise RuntimeError(f"no saved copy of {key}" + (f" at {at}" if at else ""))


def purge(root, older_than_days=None, now=None) -> int:
    root = Path(root)
    now = time.time() if now is None else now
    removed = 0
    if not root.is_dir():
        return 0
    for sd in [d for d in root.iterdir() if d.is_dir()]:
        if older_than_days is not None:
            ts = _parse(sd.name)
            if ts is None or now - ts < older_than_days * 86400:
                continue
        removed += sum(1 for p in sd.rglob("*") if p.is_file())
        shutil.rmtree(sd)
    return removed
