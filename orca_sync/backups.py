"""Browse the sync repo's history, tag snapshots and restore old versions of config files."""
import re
import shutil
import subprocess
from . import procs
import time
from dataclasses import dataclass

_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}([T ]\d{2}:\d{2}(:\d{2})?)?$")
_NAME = re.compile(r"[^A-Za-z0-9._-]+")
_ROOTS = ("files/", "memory/", "agents/")


@dataclass
class Backup:
    commit: str
    when: str
    subject: str
    files: int


@dataclass
class RestoreItem:
    key: str
    status: str            # restored | same | unmapped | missing
    path: object = None


def _git(paths, *args, check=True, binary=False):
    r = procs.run(["git", "-C", str(paths.repo), *args], capture_output=True, check=False)
    if check and r.returncode != 0:
        raise RuntimeError(r.stderr.decode("utf-8", "replace").strip() or "git failed")
    return r.stdout if binary else r.stdout.decode("utf-8", "replace")


def list_backups(paths, limit: int = 20) -> list:
    out = _git(paths, "log", f"-n{limit}", "--format=%x01%H%x09%cI%x09%s", "--name-only")
    items = []
    for block in out.split("\x01")[1:]:
        head, _, rest = block.partition("\n")
        commit, when, subject = (head.split("\t") + ["", ""])[:3]
        files = [l for l in rest.splitlines() if l.strip()]
        items.append(Backup(commit, when, subject, len(files)))
    return items


def snapshot(paths, name: str = "") -> str:
    tag = "snap/" + time.strftime("%Y%m%d-%H%M%S") + (("-" + _NAME.sub("-", name).strip("-")) if name else "")
    _git(paths, "tag", tag)
    _git(paths, "push", "origin", tag)
    return tag


def resolve(paths, spec: str) -> str:
    if _DATE.match(spec):
        text = spec.replace("T", " ")
        fmt = "%Y-%m-%d %H:%M:%S" if text.count(":") == 2 else "%Y-%m-%d %H:%M" if ":" in text else "%Y-%m-%d"
        try:
            epoch = int(time.mktime(time.strptime(text, fmt)))
        except (ValueError, OverflowError):
            raise RuntimeError(f"invalid date: {spec}")
        sha = _git(paths, "rev-list", "-1", f"--before={epoch}", "HEAD").strip()
        if not sha:
            raise RuntimeError(f"no sync commit exists before {spec}")
        return sha
    r = procs.run(["git", "-C", str(paths.repo), "rev-parse", "--verify", f"{spec}^{{commit}}"],
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"unknown snapshot, commit or date: {spec}")
    return r.stdout.strip()


def _keys_at(paths, commit: str) -> list:
    out = _git(paths, "ls-tree", "-r", "--name-only", commit)
    return [l for l in out.splitlines() if l.startswith(_ROOTS)]


def _content_at(paths, commit: str, key: str):
    r = procs.run(["git", "-C", str(paths.repo), "show", f"{commit}:{key}"], capture_output=True)
    return r.stdout if r.returncode == 0 else None


def restore(paths, spec: str, key=None, all_=False, dry_run=False, now=None) -> list:
    from .sync import build_engine
    if not key and not all_:
        raise RuntimeError("pass --key KEY or --all")
    commit = resolve(paths, spec)
    engine = build_engine(paths)
    keys = [key] if key else _keys_at(paths, commit)
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(time.time() if now is None else now))
    items = []
    for k in keys:
        data = _content_at(paths, commit, k)
        if data is None:
            items.append(RestoreItem(k, "missing"))
            continue
        local = engine.key_to_path(k)
        if local is None:
            items.append(RestoreItem(k, "unmapped"))
            continue
        data = engine.decode_repo_bytes(k, data, local)
        current = local.read_bytes() if local.is_file() else None
        if current == data:
            items.append(RestoreItem(k, "same", local))
            continue
        if not dry_run:
            if current is not None:
                backup = paths.restore_backups_dir / stamp / k
                backup.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(local, backup)
            local.parent.mkdir(parents=True, exist_ok=True)
            local.write_bytes(data)
        items.append(RestoreItem(k, "restored", local))
    return items
