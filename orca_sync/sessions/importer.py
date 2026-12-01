"""Other devices' exchange folders -> local ~/.claude/projects (path-localised)."""
import shutil
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from .common import iter_lines, read_json, write_atomic, write_json
from .fork import fork_line
from .pathrewrite import localise_line, normalise_line


@dataclass
class ImportReport:
    created: list = field(default_factory=list)
    extended: list = field(default_factory=list)
    forked: list = field(default_factory=list)
    skipped_live: list = field(default_factory=list)
    skipped_unknown: list = field(default_factory=list)


def relation(local_lines, incoming_lines) -> str:
    li, ii = iter(local_lines), iter(incoming_lines)
    while True:
        l, i = next(li, None), next(ii, None)
        if l is None and i is None:
            return "equal"
        if l is None:
            return "extends"
        if i is None:
            return "behind"
        if l != i:
            return "diverged"


def _local_project_dir(claude_home: Path, mapper, pid: str) -> Path:
    projects = claude_home / "projects"
    if projects.is_dir():
        for d in projects.iterdir():
            if d.is_dir() and mapper.id_for_encoded(d.name) == pid:
                return d
    return projects / mapper.encoded_for_id(pid)


def _localised(path: Path, root: str, old_sid: str = "", new_sid: str = ""):
    for line in iter_lines(path):
        line = localise_line(line, root)
        yield fork_line(line, old_sid, new_sid) if new_sid else line


def _normalised_local(path: Path, root: str, local_sid: str = "", incoming_sid: str = ""):
    for line in iter_lines(path):
        line = normalise_line(line, root)
        yield fork_line(line, local_sid, incoming_sid) if local_sid else line


def _copy_folder(src: Path, dst: Path) -> None:
    if src.is_dir():
        shutil.copytree(src, dst, dirs_exist_ok=True)


def import_sessions(claude_home, exchange, tmp_dir, own_device_id, mapper, manifest, device,
                    state_path, quiet_secs=30, now=None, dry_run=False) -> ImportReport:
    now = time.time() if now is None else now
    claude_home, exchange = Path(claude_home), Path(exchange)
    rep = ImportReport()
    if not exchange.is_dir():
        return rep
    state = read_json(state_path)
    seen = state.setdefault("seen", {})
    forks = state.setdefault("forks", {})
    for dev_dir in sorted(exchange.iterdir()):
        if (not dev_dir.is_dir() or dev_dir.name.startswith(".")
                or dev_dir.name == own_device_id):
            continue
        for pdir in sorted(dev_dir.iterdir()):
            if not pdir.is_dir() or pdir.name.startswith("."):
                continue
            pid = pdir.name
            project = manifest.get(pid)
            if project is None:
                rep.skipped_unknown.append(pid)
                continue
            root = device.local_path(project)
            local_dir = _local_project_dir(claude_home, mapper, pid)
            for inc in sorted(pdir.glob("*.jsonl")):
                st = inc.stat()
                key = f"{dev_dir.name}/{pid}/{inc.name}"
                sig = [st.st_size, st.st_mtime_ns]
                if seen.get(key) == sig:
                    continue
                if now - st.st_mtime < quiet_secs:
                    rep.skipped_live.append(key)
                    continue
                outcome = _import_one(inc, key, root, local_dir, forks, now, quiet_secs,
                                      tmp_dir, dry_run)
                if outcome == "live":
                    rep.skipped_live.append(key)
                    continue
                if outcome in ("created", "extended", "forked"):
                    getattr(rep, outcome).append(key)
                if not dry_run:
                    seen[key] = sig
    if not dry_run:
        write_json(state_path, state)
    return rep


def _import_one(inc: Path, key: str, root: str, local_dir: Path, forks: dict,
                now: float, quiet_secs: int, tmp_dir, dry_run: bool) -> str:
    old_sid = inc.stem
    fork_sid = forks.get(key, "")
    target_sid = fork_sid or old_sid
    target = local_dir / f"{target_sid}.jsonl"
    src_folder = inc.parent / old_sid

    def write(dest_sid: str) -> None:
        dest = local_dir / f"{dest_sid}.jsonl"
        new = dest_sid if dest_sid != old_sid else ""
        write_atomic(tmp_dir, dest, _localised(inc, root, old_sid, new))
        _copy_folder(src_folder, local_dir / dest_sid)

    if not target.exists():
        if not dry_run:
            write(target_sid)
        return "created"
    if now - target.stat().st_mtime < quiet_secs:
        return "live"
    cmp_local = _normalised_local(target, root, fork_sid, old_sid if fork_sid else "")
    rel = relation(cmp_local, iter_lines(inc))
    if rel in ("equal", "behind"):
        return "same"
    if rel == "extends":
        if not dry_run:
            write(target_sid)
        return "extended"
    new_sid = str(uuid.uuid4())
    if not dry_run:
        forks[key] = new_sid
        write(new_sid)
    return "forked"
