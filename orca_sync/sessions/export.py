"""Local ~/.claude/projects -> exchange/<device-id>/<project-id>/ (path-normalised)."""
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path

from .common import iter_lines, read_json, write_atomic, write_json
from .pathrewrite import normalise_line


@dataclass
class ExportReport:
    exported: list = field(default_factory=list)
    skipped_live: list = field(default_factory=list)
    skipped_unknown: list = field(default_factory=list)
    skipped_old: int = 0


def export_sessions(claude_home, exchange, tmp_dir, device_id, mapper, manifest, device,
                    max_age_days=60, quiet_secs=30, now=None, dry_run=False) -> ExportReport:
    now = time.time() if now is None else now
    rep = ExportReport()
    projects = Path(claude_home) / "projects"
    if not projects.is_dir():
        return rep
    out_root = Path(exchange) / device_id
    man_path = out_root / ".manifest.json"
    sigs = read_json(man_path)
    for d in sorted(projects.iterdir()):
        if not d.is_dir():
            continue
        pid = mapper.id_for_encoded(d.name)
        if not pid:
            rep.skipped_unknown.append(d.name)
            continue
        root = device.local_path(manifest.get(pid))
        for f in sorted(d.glob("*.jsonl")):
            st = f.stat()
            age = now - st.st_mtime
            if age > max_age_days * 86400:
                rep.skipped_old += 1
                continue
            if age < quiet_secs:
                rep.skipped_live.append(f.name)
                continue
            key = f"{pid}/{f.name}"
            sig = [st.st_size, st.st_mtime_ns]
            if sigs.get(key) == sig:
                continue
            rep.exported.append(key)
            if dry_run:
                continue
            write_atomic(tmp_dir, out_root / pid / f.name,
                         (normalise_line(line, root) for line in iter_lines(f)))
            sub = d / f.stem
            if sub.is_dir():
                shutil.copytree(sub, out_root / pid / f.stem, dirs_exist_ok=True)
            sigs[key] = sig
    if not dry_run and sigs:
        write_json(man_path, sigs)
    return rep
