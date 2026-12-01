"""Other devices' exchange folders -> local agent session stores (path-localised)."""
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from .adapters import ClaudeSessions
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
    errors: list = field(default_factory=list)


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


def _localised(path: Path, root: str, old_sid: str = "", new_sid: str = ""):
    for line in iter_lines(path):
        line = localise_line(line, root)
        yield fork_line(line, old_sid, new_sid) if new_sid else line


def _normalised_local(path: Path, root: str, local_sid: str = "", incoming_sid: str = ""):
    for line in iter_lines(path):
        line = normalise_line(line, root)
        yield fork_line(line, local_sid, incoming_sid) if local_sid else line


def import_all(adapters, exchange, tmp_dir, own_device_id, manifest, device, state_path,
               quiet_secs=30, now=None, dry_run=False) -> ImportReport:
    now = time.time() if now is None else now
    exchange = Path(exchange)
    rep = ImportReport()
    if not exchange.is_dir():
        return rep
    by_agent = {a.agent_id: a for a in adapters}
    state = read_json(state_path)
    seen = state.setdefault("seen", {})
    forks = state.setdefault("forks", {})
    for dev_dir in sorted(exchange.iterdir()):
        if (not dev_dir.is_dir() or dev_dir.name.startswith(".")
                or dev_dir.name == own_device_id):
            continue
        for adir in sorted(dev_dir.iterdir()):
            ad = by_agent.get(adir.name)
            if ad is None or not adir.is_dir():
                continue
            for pdir in sorted(adir.iterdir()):
                if not pdir.is_dir() or pdir.name.startswith("."):
                    continue
                pid = pdir.name
                project = manifest.get(pid)
                if project is None:
                    rep.skipped_unknown.append(pid)
                    continue
                root = device.local_path(project)
                files = pdir.rglob("*.jsonl") if ad.recursive else pdir.glob("*.jsonl")
                for inc in sorted(files):
                    rel = inc.relative_to(pdir).as_posix()
                    st = inc.stat()
                    key = f"{dev_dir.name}/{ad.agent_id}/{pid}/{rel}"
                    sig = [st.st_size, st.st_mtime_ns]
                    if seen.get(key) == sig:
                        continue
                    if now - st.st_mtime < quiet_secs:
                        rep.skipped_live.append(key)
                        continue
                    outcome = _import_one(ad, pid, inc, rel, key, root, forks, now,
                                          quiet_secs, tmp_dir, dry_run)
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


def _import_one(ad, pid, inc: Path, rel: str, key: str, root: str, forks: dict,
                now: float, quiet_secs: int, tmp_dir, dry_run: bool) -> str:
    old_sid = ad.sid_of(rel)
    fork_sid = forks.get(key, "")
    target_rel = ad.fork_rel(rel, old_sid, fork_sid) if fork_sid else rel
    target = ad.target(pid, target_rel)

    def write(dest_rel: str, dest_sid: str) -> None:
        dest = ad.target(pid, dest_rel)
        new = dest_sid if dest_sid != old_sid else ""
        write_atomic(tmp_dir, dest, _localised(inc, root, old_sid, new))
        ad.copy_extra(inc, dest, old_sid, dest_sid)

    if not target.exists():
        if not dry_run:
            write(target_rel, fork_sid or old_sid)
        return "created"
    if now - target.stat().st_mtime < quiet_secs:
        return "live"
    cmp_local = _normalised_local(target, root, fork_sid, old_sid if fork_sid else "")
    rel_state = relation(cmp_local, iter_lines(inc))
    if rel_state in ("equal", "behind"):
        return "same"
    if rel_state == "extends":
        if not dry_run:
            write(target_rel, fork_sid or old_sid)
        return "extended"
    new_sid = str(uuid.uuid4())
    if not dry_run:
        forks[key] = new_sid
        write(ad.fork_rel(rel, old_sid, new_sid), new_sid)
    return "forked"


def import_sessions(claude_home, exchange, tmp_dir, own_device_id, mapper, manifest, device,
                    state_path, **kw):
    """Claude-only convenience wrapper (kept for the original call signature)."""
    return import_all([ClaudeSessions(claude_home, mapper)], exchange, tmp_dir, own_device_id,
                      manifest, device, state_path, **kw)
