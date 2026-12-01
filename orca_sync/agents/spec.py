"""Declarative description of an AI agent whose configuration should be synced."""
import fnmatch
import json
import os
import re
from dataclasses import asdict, dataclass, field
from functools import lru_cache
from pathlib import Path

GLOBAL_DENY_PARTS = {".git", "node_modules", "__pycache__", "cache", "tmp", ".tmp", "logs",
                     "sessions", "archived_sessions", ".sandbox", ".sandbox-bin",
                     ".sandbox-secrets"}
GLOBAL_DENY_NAMES = ("auth.json", "auth*.json", "*oauth*", "*token*", "*secret*",
                     "*credential*", "*.key", "*.pem", "*.sqlite*", "*.db", "*.db-*", "*.log")
_ID_RE = re.compile(r"^[a-z0-9_-]+$")


@lru_cache(maxsize=None)
def glob_to_regex(pattern: str) -> re.Pattern:
    out, i = [], 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif pattern[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(pattern[i]))
            i += 1
    return re.compile("^" + "".join(out) + "$")


@dataclass
class AgentSpec:
    id: str
    home: str
    allow: list = field(default_factory=list)
    deny: list = field(default_factory=list)
    transform: dict = field(default_factory=dict)

    def home_path(self) -> Path:
        return Path(os.path.expanduser(self.home))

    def _denied(self, rel: str) -> bool:
        parts = rel.split("/")
        if any(p in GLOBAL_DENY_PARTS for p in parts[:-1]):
            return True
        name = parts[-1].lower()
        if any(fnmatch.fnmatchcase(name, pat) for pat in GLOBAL_DENY_NAMES):
            return True
        return any(glob_to_regex(p).match(rel) for p in self.deny)

    def matches(self, rel: str) -> bool:
        if not rel or rel.startswith("/") or "\\" in rel or ".." in rel.split("/"):
            return False
        if self._denied(rel):
            return False
        return any(glob_to_regex(p).match(rel) for p in self.allow)

    def transform_for(self, rel: str):
        for pattern, name in self.transform.items():
            if glob_to_regex(pattern).match(rel):
                return name
        return None

    def iter_rel_files(self):
        home = self.home_path()
        if not home.is_dir():
            return
        for dirpath, dirnames, filenames in os.walk(home):
            dirnames[:] = [d for d in dirnames if d not in GLOBAL_DENY_PARTS]
            for name in filenames:
                rel = Path(dirpath, name).relative_to(home).as_posix()
                if self.matches(rel):
                    yield rel


def load_specs(user_file=None) -> list:
    from .builtin import BUILTIN
    specs = {k: AgentSpec(**asdict(v)) for k, v in BUILTIN.items()}
    if user_file is not None and Path(user_file).is_file():
        try:
            data = json.loads(Path(user_file).read_text(encoding="utf-8"))
        except ValueError as e:
            raise RuntimeError(f"invalid agents.json: {e}")
        for agent_id, cfg in (data.get("agents") or {}).items():
            if agent_id == "claude":
                continue
            if not _ID_RE.match(agent_id):
                raise RuntimeError(f"invalid agent id {agent_id!r} (use a-z, 0-9, _ and -)")
            specs[agent_id] = AgentSpec(
                id=agent_id, home=cfg["home"], allow=list(cfg.get("allow", [])),
                deny=list(cfg.get("deny", [])), transform=dict(cfg.get("transform", {})))
    return list(specs.values())
