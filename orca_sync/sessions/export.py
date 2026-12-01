"""Local agent session stores -> exchange/<device-id>/<agent>/<project-id>/ (path-normalised)."""
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path

from .adapters import ClaudeSessions
from .common import iter_lines, read_json, write_atomic, write_json
from .pathrewrite import normalise_line


@dataclass
class ExportReport:
    exported: list = field(default_factory=list)
    skipped_live: list = field(default_factory=list)
    skipped_unknown: list = field(default_factory=list)
    skipped_old: int = 0


def export_all(adapters, exchange, tmp_dir, device_id, manifest, device,
               max_age_days=60, quiet_secs=30, now=None, dry_run=False) -> ExportReport:
    now = time.time() if now is None else now
    rep = ExportReport()
    out_root = Path(exchange) / device_id
    man_path = out_root / ".manifest.json"
    sigs = read_json(man_path)
    for ad in adapters:
        found = ad.discover()
        rep.skipped_unknown.extend(found.unknown)
        for ref in found.refs:
            st = ref.path.stat()
            age = now - st.st_mtime
            if age > max_age_days * 86400:
                rep.skipped_old += 1
                continue
            if age < quiet_secs:
                rep.skipped_live.append(ref.path.name)
                continue
            key = f"{ad.agent_id}/{ref.project_id}/{ref.rel}"
            sig = [st.st_size, st.st_mtime_ns]
            if sigs.get(key) == sig:
                continue
            rep.exported.append(key)
            if dry_run:
                continue
            root = device.local_path(manifest.get(ref.project_id))
            dest = out_root / ad.agent_id / ref.project_id / ref.rel
            write_atomic(tmp_dir, dest,
                         (normalise_line(line, root) for line in iter_lines(ref.path)))
            if ref.extra is not None:
                shutil.copytree(ref.extra, dest.parent / ref.sid, dirs_exist_ok=True)
            sigs[key] = sig
    if not dry_run and sigs:
        write_json(man_path, sigs)
    return rep


def export_sessions(claude_home, exchange, tmp_dir, device_id, mapper, manifest, device, **kw):
    """Claude-only convenience wrapper (kept for the original call signature)."""
    return export_all([ClaudeSessions(claude_home, mapper)], exchange, tmp_dir, device_id,
                      manifest, device, **kw)
