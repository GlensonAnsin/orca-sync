"""Three-way file merge between agent homes (local) and the repo mirror."""
import hashlib
import json
import os
import shutil
import stat
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import allowlist
from .agents.transforms import TRANSFORMS
from .pathmap import PathMapper
from .secret_scan import scan_file, scan_text


def sha(path):
    if path is None or not path.is_file():
        return None
    return hashlib.sha256(path.read_bytes()).hexdigest()


def sha_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@dataclass
class Report:
    pushed: list = field(default_factory=list)
    pulled: list = field(default_factory=list)
    conflicts: list = field(default_factory=list)
    blocked: list = field(default_factory=list)


class Engine:
    def __init__(self, claude_home: Path, repo_dir: Path, state_path: Path,
                 conflicts_dir: Path, mapper: PathMapper, agents=()):
        self.home = Path(claude_home)
        self.repo = Path(repo_dir)
        self.state_path = Path(state_path)
        self.conflicts_dir = Path(conflicts_dir)
        self.mapper = mapper
        self.agents = list(agents)
        self._pending_state: dict = {}

    def _spec(self, agent_id: str):
        return next((a for a in self.agents if a.id == agent_id), None)

    # ---- key mapping -------------------------------------------------
    def _local_to_key(self, rel: str):
        if allowlist.is_allowed(rel):
            return "files/" + rel
        m = allowlist.memory_match(rel)
        if m:
            pid = self.mapper.id_for_encoded(m[0])
            if pid and "/" not in pid and pid not in ("", ".", ".."):
                return f"memory/{pid}/{m[1]}"
        return None

    def _key_to_local(self, key: str):
        if key.startswith("files/"):
            rel = key[len("files/"):]
            return rel if allowlist.is_allowed(rel) else None
        if key.startswith("memory/"):
            parts = key.split("/", 2)
            if len(parts) < 3:
                return None
            enc = self.mapper.encoded_for_id(parts[1])
            if not enc:
                return None
            rel = f"projects/{enc}/memory/{parts[2]}"
            return rel if allowlist.memory_match(rel) else None
        return None

    def _key_to_path(self, key: str):
        if key.startswith("agents/"):
            parts = key.split("/", 2)
            if len(parts) < 3:
                return None
            spec = self._spec(parts[1])
            if spec is None or not spec.matches(parts[2]):
                return None
            return spec.home_path() / parts[2]
        rel = self._key_to_local(key)
        return self.home / rel if rel else None

    def _transform_for(self, key: str):
        if not key.startswith("agents/"):
            return None
        parts = key.split("/", 2)
        spec = self._spec(parts[1]) if len(parts) == 3 else None
        name = spec.transform_for(parts[2]) if spec else None
        return TRANSFORMS.get(name) if name else None

    # ---- discovery ---------------------------------------------------
    def _local_keys(self) -> dict:
        roots = [self.home / n for n in ("skills", "agents", "commands")]
        roots += list((self.home / "projects").glob("*/memory"))
        files = [self.home / n for n in allowlist.ALLOW_FILES]
        for root in roots:
            if root.is_dir():
                files += [p for p in root.rglob("*") if p.is_file()]
        out = {}
        for p in files:
            if not p.is_file():
                continue
            key = self._local_to_key(p.relative_to(self.home).as_posix())
            if key:
                out[key] = p
        for spec in self.agents:
            home = spec.home_path()
            for rel in spec.iter_rel_files():
                out[f"agents/{spec.id}/{rel}"] = home / rel
        return out

    def _repo_keys(self) -> set:
        keys = set()
        for top in ("files", "memory", "agents"):
            root = self.repo / top
            if root.is_dir():
                keys |= {p.relative_to(self.repo).as_posix()
                         for p in root.rglob("*") if p.is_file()}
        return keys

    # ---- state -------------------------------------------------------
    def _load_state(self) -> dict:
        try:
            return json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def save_state(self) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.state_path.write_text(json.dumps(self._pending_state, indent=1), encoding="utf-8")

    # ---- merge -------------------------------------------------------
    @staticmethod
    def _copy(src: Path, dst: Path) -> None:
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)
        shutil.copymode(src, dst)
        # Files from Windows carry no executable bit; scripts with a shebang need one on POSIX.
        if os.name == "posix":
            with open(dst, "rb") as f:
                if f.read(2) == b"#!":
                    dst.chmod(dst.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

    @staticmethod
    def _write(path: Path, data: bytes) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    @staticmethod
    def _local_view(path: Path, transform):
        """The bytes that would be pushed for this local file (None if it does not exist)."""
        if not path.is_file():
            return None
        data = path.read_bytes()
        return transform.push(data) if transform else data

    def run(self, dry_run: bool = False) -> Report:
        state = self._load_state()
        local = self._local_keys()
        rep = Report()
        for key in sorted(set(local) | self._repo_keys()):
            repo_path = self.repo / key
            lp = local.get(key) or self._key_to_path(key)
            if lp is None:
                continue
            transform = self._transform_for(key)
            try:
                view = self._local_view(lp, transform)
            except ValueError:
                rep.blocked.append((key, ["unparseable"]))
                continue
            l = sha_bytes(view) if view is not None else None
            r, b = sha(repo_path), state.get(key)
            if l == r:
                if l:
                    state[key] = l
                continue
            if l is None:
                action = "pull"
            elif r is None:
                action = "push"
            elif l == b:
                action = "pull"
            elif r == b:
                action = "push"
            else:
                action = "conflict"
            if action == "conflict":
                rep.conflicts.append(key)
                if not dry_run:
                    dest = self.conflicts_dir / key.replace("/", "__") / time.strftime("%Y%m%d-%H%M%S")
                    self._copy(repo_path, dest)
                action = "push"
            if action == "push":
                findings = (scan_text(view.decode("utf-8", errors="ignore"))
                            if transform else scan_file(lp))
                if findings:
                    rep.blocked.append((key, findings))
                    continue
                rep.pushed.append(key)
                if not dry_run:
                    if transform:
                        self._write(repo_path, view)
                    else:
                        self._copy(lp, repo_path)
                    state[key] = l
            else:
                rep.pulled.append(key)
                if not dry_run:
                    if transform:
                        local_bytes = lp.read_bytes() if lp.is_file() else None
                        self._write(lp, transform.pull(repo_path.read_bytes(), local_bytes))
                    else:
                        self._copy(repo_path, lp)
                    state[key] = r
        if not dry_run:
            self._pending_state = state
        return rep
