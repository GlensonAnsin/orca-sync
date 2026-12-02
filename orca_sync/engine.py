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
from .crypto import PlainCodec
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
    deleted: list = field(default_factory=list)
    trashed: list = field(default_factory=list)


class Engine:
    def __init__(self, claude_home: Path, repo_dir: Path, state_path: Path,
                 conflicts_dir: Path, mapper: PathMapper, agents=(),
                 trash_dir=None, allow_mass_delete: bool = False, codec=None):
        self.home = Path(claude_home)
        self.repo = Path(repo_dir)
        self.state_path = Path(state_path)
        self.conflicts_dir = Path(conflicts_dir)
        self.mapper = mapper
        self.agents = list(agents)
        self.trash_dir = Path(trash_dir) if trash_dir is not None else None
        self.allow_mass_delete = allow_mass_delete
        self.codec = codec or PlainCodec()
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

    def key_to_path(self, key: str):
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

    def _root_available(self, key: str) -> bool:
        if key.startswith("agents/"):
            spec = self._spec(key.split("/", 2)[1])
            return spec is not None and spec.home_path().is_dir()
        return self.home.is_dir()

    def _transform_for(self, key: str):
        if not key.startswith("agents/"):
            return None
        parts = key.split("/", 2)
        spec = self._spec(parts[1]) if len(parts) == 3 else None
        name = spec.transform_for(parts[2]) if spec else None
        return TRANSFORMS.get(name) if name else None

    def decode_repo_bytes(self, key: str, data: bytes, local_path: Path) -> bytes:
        """Turn bytes read from the repo for `key` into what should be written locally."""
        if self.codec.encrypting:
            data = self.codec.decrypt(data)
        transform = self._transform_for(key)
        if transform:
            local_bytes = local_path.read_bytes() if local_path.is_file() else None
            return transform.pull(data, local_bytes)
        return data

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
                         for p in root.rglob("*") if p.is_file() and p.name != ".orca-project"}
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
        self.codec.save_cache()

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

    def _repo_read(self, path: Path) -> bytes:
        data = path.read_bytes()
        return self.codec.decrypt(data) if self.codec.encrypting else data

    def _repo_hash(self, path: Path):
        if not path.is_file():
            return None
        if not self.codec.encrypting:
            return sha(path)
        raw = path.read_bytes()
        cipher_sha = sha_bytes(raw)
        cached = self.codec.cache_get(cipher_sha)
        if cached:
            return cached
        plain_sha = sha_bytes(self.codec.decrypt(raw))
        self.codec.cache_put(cipher_sha, plain_sha)
        return plain_sha

    def _repo_write(self, path: Path, plain: bytes, plain_sha: str) -> None:
        cipher = self.codec.encrypt(plain)
        self._write(path, cipher)
        self.codec.cache_put(sha_bytes(cipher), plain_sha)

    def _write_local(self, dst: Path, data: bytes) -> None:
        self._write(dst, data)
        if os.name == "posix" and data[:2] == b"#!":
            dst.chmod(dst.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

    def _prune_empty(self, directory: Path) -> None:
        while directory != self.repo and directory.is_dir() and not any(directory.iterdir()):
            directory.rmdir()
            directory = directory.parent

    def run(self, dry_run: bool = False) -> Report:
        state = self._load_state()
        tracked = len(state)
        local = self._local_keys()
        repo_keys = self._repo_keys()
        rep = Report()
        pending = []   # deferred deletions: (kind, key, local_path, repo_path)
        for key in sorted(set(local) | repo_keys):
            repo_path = self.repo / key
            lp = local.get(key) or self.key_to_path(key)
            if lp is None:
                continue
            transform = self._transform_for(key)
            try:
                view = self._local_view(lp, transform)
            except ValueError:
                rep.blocked.append((key, ["unparseable"]))
                continue
            l = sha_bytes(view) if view is not None else None
            r, b = self._repo_hash(repo_path), state.get(key)
            if l == r:
                if l:
                    state[key] = l
                continue
            if l is None:
                if (self.trash_dir is not None and b is not None and r == b
                        and self._root_available(key)):
                    pending.append(("delete_remote", key, lp, repo_path))
                    continue
                action = "pull"
            elif r is None:
                if self.trash_dir is not None and b is not None and l == b:
                    pending.append(("trash_local", key, lp, repo_path))
                    continue
                action = "push"
            elif l == b:
                action = "pull"
            elif r == b:
                action = "push"
            else:
                action = "conflict"
            if action == "conflict":
                rep.conflicts.append(key)
                dest = self.conflicts_dir / time.strftime("%Y%m%d-%H%M%S") / key
                if b is None:
                    # First time this device sees the file: the shared copy wins, so a
                    # new computer adopts the main setup. Its own version is kept aside.
                    if not dry_run:
                        self._copy(lp, dest)
                    action = "pull"
                else:
                    if not dry_run:
                        if self.codec.encrypting:
                            self._write(dest, self._repo_read(repo_path))
                        else:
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
                    if self.codec.encrypting:
                        self._repo_write(repo_path, view if transform else lp.read_bytes(), l)
                    elif transform:
                        self._write(repo_path, view)
                    else:
                        self._copy(lp, repo_path)
                    state[key] = l
            else:
                rep.pulled.append(key)
                if not dry_run:
                    if transform:
                        local_bytes = lp.read_bytes() if lp.is_file() else None
                        self._write(lp, transform.pull(self._repo_read(repo_path), local_bytes))
                    elif self.codec.encrypting:
                        self._write_local(lp, self._repo_read(repo_path))
                    else:
                        self._copy(repo_path, lp)
                    state[key] = r
        if pending:
            limit = max(10, int(0.2 * tracked))
            if len(pending) > limit and not self.allow_mass_delete:
                rep.blocked.append(("*", [f"mass deletion blocked: {len(pending)} files "
                                          "(re-run with --allow-mass-delete if intended)"]))
            else:
                stamp = time.strftime("%Y%m%d-%H%M%S")
                for kind, key, lp, repo_path in pending:
                    if kind == "delete_remote":
                        rep.deleted.append(key)
                        if not dry_run:
                            repo_path.unlink(missing_ok=True)
                            self._prune_empty(repo_path.parent)
                            state.pop(key, None)
                    else:
                        rep.trashed.append(key)
                        if not dry_run:
                            dest = self.trash_dir / stamp / key
                            dest.parent.mkdir(parents=True, exist_ok=True)
                            shutil.move(str(lp), str(dest))
                            state.pop(key, None)
        if not dry_run:
            universe = set(local) | repo_keys
            for stale in [k for k in state if k not in universe]:
                del state[stale]
            self._pending_state = state
        return rep
