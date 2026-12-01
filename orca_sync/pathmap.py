"""Project identity: stable id <-> per-device local path <-> Claude's encoded folder."""
import json
import os
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path


def encode_path(p) -> str:
    return re.sub(r"[^A-Za-z0-9]", "-", str(p))


@dataclass
class Project:
    id: str
    remote: str = ""
    branch: str = "main"


@dataclass
class Manifest:
    projects: list[Project] = field(default_factory=list)

    @classmethod
    def load(cls, path: Path) -> "Manifest":
        path = Path(path)
        if not path.exists():
            return cls([])
        data = json.loads(path.read_text(encoding="utf-8"))
        return cls([Project(**p) for p in data.get("projects", [])])

    def save(self, path: Path) -> None:
        Path(path).write_text(
            json.dumps({"projects": [asdict(p) for p in self.projects]}, indent=2) + "\n",
            encoding="utf-8")

    def get(self, pid: str):
        return next((p for p in self.projects if p.id == pid), None)

    def upsert(self, project: Project) -> None:
        for i, p in enumerate(self.projects):
            if p.id == project.id:
                self.projects[i] = project
                return
        self.projects.append(project)


@dataclass
class Device:
    base_dir: str
    overrides: dict = field(default_factory=dict)

    @classmethod
    def load(cls, path: Path) -> "Device":
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls(data["base_dir"], data.get("overrides", {}))

    def save(self, path: Path) -> None:
        Path(path).write_text(
            json.dumps({"base_dir": self.base_dir, "overrides": self.overrides}, indent=2) + "\n",
            encoding="utf-8")

    def local_path(self, project: Project) -> str:
        return self.overrides.get(project.id) or os.path.join(self.base_dir, project.id)


class PathMapper:
    def __init__(self, manifest: Manifest, device: Device):
        self._exact: dict[str, str] = {}
        self._by_enc: dict[str, str] = {}  # lower-cased, for case-insensitive filesystems
        self._by_id: dict[str, str] = {}
        for pr in manifest.projects:
            enc = encode_path(device.local_path(pr))
            self._exact[enc] = pr.id
            self._by_enc[enc.lower()] = pr.id
            self._by_id[pr.id] = enc

    def id_for_encoded(self, enc: str):
        return self._exact.get(enc) or self._by_enc.get(enc.lower())

    def encoded_for_id(self, pid: str):
        return self._by_id.get(pid)
