"""Per-agent knowledge needed by the generic session exporter and importer."""
import json
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from .pathrewrite import PLACEHOLDER, normalise_path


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


_UUID_TAIL = re.compile(
    r"([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})\.jsonl$")


class CodexSessions:
    """Codex CLI: ~/.codex/sessions/YYYY/MM/DD/rollout-<time>-<uuid>.jsonl, project taken
    from the working directory recorded inside the file."""
    agent_id = "codex"
    recursive = True

    def __init__(self, codex_home, manifest, device):
        self.home = Path(codex_home)
        self.roots = {p.id: device.local_path(p) for p in manifest.projects}

    def _project_for(self, cwd: str):
        best, best_len = None, -1
        for pid, root in self.roots.items():
            if normalise_path(cwd, root).startswith(PLACEHOLDER) and len(root) > best_len:
                best, best_len = pid, len(root)
        return best

    @staticmethod
    def _first_cwd(path: Path):
        with open(path, "rb") as f:
            for i, line in enumerate(f):
                if i >= 20:
                    break
                try:
                    obj = json.loads(line)
                except ValueError:
                    continue
                payload = obj.get("payload") if isinstance(obj, dict) else None
                if isinstance(payload, dict) and isinstance(payload.get("cwd"), str):
                    return payload["cwd"]
        return None

    def discover(self) -> Discovery:
        out, unknown = Discovery(), set()
        base = self.home / "sessions"
        if not base.is_dir():
            return out
        for f in sorted(base.rglob("rollout-*.jsonl")):
            m = _UUID_TAIL.search(f.name)
            if not m:
                continue
            cwd = self._first_cwd(f)
            pid = self._project_for(cwd) if cwd else None
            if pid is None:
                unknown.add(cwd or f.name)
                continue
            out.refs.append(SessionRef(f, f.relative_to(base).as_posix(), pid, m.group(1)))
        out.unknown = sorted(unknown)
        return out

    def target(self, pid: str, rel: str) -> Path:
        return self.home / "sessions" / rel

    def sid_of(self, rel: str) -> str:
        m = _UUID_TAIL.search(rel)
        return m.group(1) if m else Path(rel).stem

    def fork_rel(self, rel: str, old_sid: str, new_sid: str) -> str:
        return rel.replace(old_sid, new_sid)

    def copy_extra(self, incoming: Path, dest: Path, old_sid: str, new_sid: str) -> None:
        return None
