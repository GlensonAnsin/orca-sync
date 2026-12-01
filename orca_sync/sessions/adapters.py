"""Per-agent knowledge needed by the generic session exporter and importer."""
import shutil
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class SessionRef:
    path: Path
    rel: str            # path inside exchange/<device>/<agent>/<project-id>/ (posix)
    project_id: str
    sid: str
    extra: Path | None = None   # companion folder to copy along (Claude: <sid>/)


@dataclass
class Discovery:
    refs: list = field(default_factory=list)
    unknown: list = field(default_factory=list)


class ClaudeSessions:
    agent_id = "claude"
    recursive = False

    def __init__(self, claude_home, mapper):
        self.home = Path(claude_home)
        self.mapper = mapper

    def discover(self) -> Discovery:
        out = Discovery()
        projects = self.home / "projects"
        if not projects.is_dir():
            return out
        for d in sorted(projects.iterdir()):
            if not d.is_dir():
                continue
            pid = self.mapper.id_for_encoded(d.name)
            if not pid:
                out.unknown.append(d.name)
                continue
            for f in sorted(d.glob("*.jsonl")):
                sub = d / f.stem
                out.refs.append(SessionRef(f, f.name, pid, f.stem, sub if sub.is_dir() else None))
        return out

    def _local_dir(self, pid: str) -> Path:
        projects = self.home / "projects"
        if projects.is_dir():
            for d in projects.iterdir():
                if d.is_dir() and self.mapper.id_for_encoded(d.name) == pid:
                    return d
        return projects / self.mapper.encoded_for_id(pid)

    def target(self, pid: str, rel: str) -> Path:
        return self._local_dir(pid) / rel

    def sid_of(self, rel: str) -> str:
        return Path(rel).stem

    def fork_rel(self, rel: str, old_sid: str, new_sid: str) -> str:
        return f"{new_sid}.jsonl"

    def copy_extra(self, incoming: Path, dest: Path, old_sid: str, new_sid: str) -> None:
        src = incoming.parent / old_sid
        if src.is_dir():
            shutil.copytree(src, dest.parent / new_sid, dirs_exist_ok=True)
