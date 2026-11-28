# orca-sync: Config Sync + Project Manifest Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A Windows CLI (`python -m orca_sync`) that syncs Claude skills/agents/commands/CLAUDE.md/keybindings and per-project memory between devices through a private git repo, and re-creates the project list (clones) on a new device.

**Architecture:** The tool keeps a git clone (`~/.orca-sync/repo`) as a mirror of an allowlisted subset of `~/.claude`. Each sync does `fetch` + `reset --hard origin/main` (the clone is only a staging mirror, so no git merges ever happen), then a three-way file merge (local vs repo vs last-synced hash), then commit + push. Project memory is stored under `memory/<project-id>/` and mapped to each device's own encoded project folder name via `projects.json` + a per-device `device.json`.

**Tech Stack:** Python 3.12 (stdlib only), `unittest`, `git`, optional `gh` (privacy check).

**Spec:** `docs/superpowers/specs/2026-11-28-orca-sync-design.md` (Layers 1 and 2, safety rules, secret scan). Layers 3 (sessions) and 4 (live watcher) are separate follow-up plans.

## Global Constraints

- Windows only; stdlib only (no third-party packages); Python 3.12.
- Sync **allowlist only** (never blocklist): `skills/`, `agents/`, `commands/`, `CLAUDE.md`, `keybindings.json`, `projects/<enc>/memory/**`.
- Never sync credentials, keys, tokens (`.credentials.json`, `*.key`, `*.pem`, anything with `credentials` in its name).
- Plugin manifests are NOT synced in v1 (they embed absolute install paths; Orca's own sync covers `enabledPlugins`/marketplaces).
- The remote repo must be private; `init` refuses a public remote (verified through `gh`).
- File deletions are not propagated in v1 (a deleted file is restored from the repo on the next sync).
- Conflict rule: local wins and is pushed; the overwritten repo version is saved under `~/.orca-sync/conflicts/`.
- Every operation supports `--dry-run`.
- Run tests with: `python -m unittest discover -s tests -v`

---

## File Structure

```
orca-sync/
  orca_sync/
    __init__.py
    __main__.py        # entry: calls cli.main()
    allowlist.py       # is_allowed(), memory_match()
    secret_scan.py     # scan_text(), scan_file()
    pathmap.py         # encode_path(), Project, Manifest, Device, PathMapper
    engine.py          # three-way merge: Engine, Report
    gitops.py          # thin git/gh wrappers
    sync.py            # Paths, init_repo, add_project, sync_once, bootstrap
    cli.py             # argparse commands
  tests/
    helpers.py         # make_remote(), make_device(), write()
    test_allowlist.py
    test_secret_scan.py
    test_pathmap.py
    test_engine.py
    test_sync.py
  README.md
```

---

### Task 1: Scaffold + allowlist

**Files:**
- Create: `orca_sync/__init__.py`, `orca_sync/__main__.py`, `orca_sync/allowlist.py`, `tests/__init__.py`, `tests/test_allowlist.py`, `.gitignore`
- Modify: `docs/superpowers/specs/2026-11-28-orca-sync-design.md` (note plugin manifests deferred)

**Interfaces:**
- Produces: `allowlist.is_allowed(rel: str) -> bool` (rel = posix path relative to `~/.claude`, for non-memory files); `allowlist.memory_match(rel: str) -> tuple[str, str] | None` returning `(encoded_project_folder, rest)` for `projects/<enc>/memory/<rest>`.

- [ ] **Step 1: Write the failing test** — `tests/test_allowlist.py`

```python
import unittest
from orca_sync import allowlist


class AllowlistTests(unittest.TestCase):
    def test_allowed_paths(self):
        for rel in ["skills/foo/SKILL.md", "agents/a.md", "commands/c.md",
                    "CLAUDE.md", "keybindings.json"]:
            self.assertTrue(allowlist.is_allowed(rel), rel)

    def test_denied_paths(self):
        for rel in [".credentials.json", "settings.json", "history.jsonl",
                    "plugins/installed_plugins.json", "projects/x/abc.jsonl",
                    "skills/../.credentials.json", "/etc/passwd",
                    "skills/foo/secret.key", "skills/foo/credentials.txt",
                    "skills/foo/.git/config", "skills/foo/node_modules/x.js",
                    "skills/a.pem", "skills\\foo.md"]:
            self.assertFalse(allowlist.is_allowed(rel), rel)

    def test_memory_match(self):
        self.assertEqual(
            allowlist.memory_match("projects/C--Users-X-p/memory/MEMORY.md"),
            ("C--Users-X-p", "MEMORY.md"))
        self.assertEqual(
            allowlist.memory_match("projects/e/memory/sub/n.md"), ("e", "sub/n.md"))
        self.assertIsNone(allowlist.memory_match("projects/e/other.jsonl"))
        self.assertIsNone(allowlist.memory_match("projects/e/memory/../x.md"))
        self.assertIsNone(allowlist.memory_match("projects/e/memory/"))


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m unittest tests.test_allowlist -v`
Expected: FAIL / ImportError (`orca_sync` has no `allowlist`).

- [ ] **Step 3: Write the implementation**

`orca_sync/__init__.py`: empty file.
`tests/__init__.py`: empty file.
`.gitignore`:
```
__pycache__/
*.pyc
```
`orca_sync/__main__.py`:
```python
from .cli import main

raise SystemExit(main())
```
`orca_sync/allowlist.py`:
```python
"""What may leave this machine. Allowlist only; everything else is ignored."""
import re

ALLOW_PREFIXES = ("skills/", "agents/", "commands/")
ALLOW_FILES = {"CLAUDE.md", "keybindings.json"}
DENY_PARTS = {".git", "node_modules", "__pycache__"}
DENY_SUFFIXES = (".key", ".pem")
_MEMORY_RE = re.compile(r"^projects/([^/]+)/memory/(.+)$")


def _safe(rel: str) -> bool:
    if not rel or rel.startswith("/") or "\\" in rel or ":" in rel:
        return False
    parts = rel.split("/")
    if any(p in ("", ".", "..") for p in parts):
        return False
    if any(p in DENY_PARTS for p in parts):
        return False
    name = parts[-1].lower()
    return not (name.endswith(DENY_SUFFIXES) or "credentials" in name)


def is_allowed(rel: str) -> bool:
    if not _safe(rel):
        return False
    return rel in ALLOW_FILES or rel.startswith(ALLOW_PREFIXES)


def memory_match(rel: str):
    if not _safe(rel):
        return None
    m = _MEMORY_RE.match(rel)
    return (m.group(1), m.group(2)) if m else None
```
Append to the spec's "Layer 1" section (Edit): `Plugin manifests (installed_plugins.json, known_marketplaces.json) are deferred in v1: they embed absolute install paths and Orca's Layer 0 already syncs enabledPlugins/marketplaces.`

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m unittest tests.test_allowlist -v`
Expected: PASS (3 tests).

- [ ] **Step 5: Commit**

```bash
git add -A
git commit -m "feat: scaffold package and sync allowlist"
```

---

### Task 2: Secret scanner

**Files:**
- Create: `orca_sync/secret_scan.py`, `tests/test_secret_scan.py`

**Interfaces:**
- Produces: `scan_text(text: str) -> list[str]` (names of matched patterns); `scan_file(path: pathlib.Path) -> list[str]` (empty for clean, binary, or >2 MB files).

- [ ] **Step 1: Write the failing test** — `tests/test_secret_scan.py`

```python
import tempfile
import unittest
from pathlib import Path
from orca_sync.secret_scan import scan_text, scan_file


class SecretScanTests(unittest.TestCase):
    def test_flags_secrets(self):
        cases = {
            "private key": "-----BEGIN RSA PRIVATE KEY-----\nabc",
            "bearer token": "Authorization: Bearer abcdefghijklmnopqrstuvwx",
            "api key": "key sk-abcdefghijklmnopqrstuvwxyz123456",
            "github token": "ghp_" + "a" * 36,
            "aws key": "AKIAABCDEFGHIJKLMNOP",
            "secret assignment": 'api_key = "abcdefghijklmnop"',
        }
        for name, text in cases.items():
            self.assertIn(name, scan_text(text), name)

    def test_clean_text(self):
        self.assertEqual(scan_text("# A skill\nUse the token carefully.\n"), [])

    def test_scan_file(self):
        with tempfile.TemporaryDirectory() as d:
            bad = Path(d) / "a.md"
            bad.write_text("-----BEGIN PRIVATE KEY-----", encoding="utf-8")
            ok = Path(d) / "b.md"
            ok.write_text("hello", encoding="utf-8")
            big = Path(d) / "c.bin"
            big.write_bytes(b"-----BEGIN PRIVATE KEY-----" + b"x" * 2_100_000)
            self.assertEqual(scan_file(bad), ["private key"])
            self.assertEqual(scan_file(ok), [])
            self.assertEqual(scan_file(big), [])


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m unittest tests.test_secret_scan -v`
Expected: ImportError.

- [ ] **Step 3: Write the implementation** — `orca_sync/secret_scan.py`

```python
"""Pre-push guard: reject files that look like they contain secrets."""
import re
from pathlib import Path

MAX_BYTES = 2_000_000

PATTERNS = [
    ("private key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("bearer token", re.compile(r"Bearer\s+[A-Za-z0-9._\-]{20,}")),
    ("api key", re.compile(r"sk-[A-Za-z0-9_\-]{20,}")),
    ("github token", re.compile(r"gh[pousr]_[A-Za-z0-9]{30,}")),
    ("aws key", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("secret assignment", re.compile(
        r"(?i)(api[_-]?key|secret|password|token)\s*[:=]\s*['\"][^'\"\s]{12,}['\"]")),
]


def scan_text(text: str) -> list[str]:
    return [name for name, rx in PATTERNS if rx.search(text)]


def scan_file(path: Path) -> list[str]:
    try:
        if path.stat().st_size > MAX_BYTES:
            return []
        return scan_text(path.read_bytes().decode("utf-8", errors="ignore"))
    except OSError:
        return []
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m unittest tests.test_secret_scan -v`
Expected: PASS (3 tests).

- [ ] **Step 5: Commit**

```bash
git add -A
git commit -m "feat: add secret scanner"
```

---

### Task 3: Path mapping and manifest

**Files:**
- Create: `orca_sync/pathmap.py`, `tests/test_pathmap.py`

**Interfaces:**
- Produces:
  - `encode_path(p) -> str` — Claude's folder-name encoding (`C:\a\b_c` → `C--a-b-c`).
  - `Project(id: str, remote: str = "", branch: str = "main")` dataclass.
  - `Manifest(projects: list[Project])` with `Manifest.load(path) -> Manifest` (missing file → empty), `.save(path)`, `.get(id) -> Project | None`, `.upsert(project)`.
  - `Device(base_dir: str, overrides: dict[str, str])` with `Device.load(path)`, `.save(path)`, `.local_path(project) -> str`.
  - `PathMapper(manifest, device)` with `.id_for_encoded(enc) -> str | None` (case-insensitive) and `.encoded_for_id(id) -> str | None`.

- [ ] **Step 1: Write the failing test** — `tests/test_pathmap.py`

```python
import tempfile
import unittest
from pathlib import Path
from orca_sync.pathmap import (Device, Manifest, PathMapper, Project,
                               encode_path)


class PathMapTests(unittest.TestCase):
    def test_encode_matches_claude_folder_names(self):
        self.assertEqual(
            encode_path(r"C:\Users\COMPUTER\orca\projects\myapp"),
            "C--Users-COMPUTER-orca-projects-myapp")
        self.assertEqual(encode_path(r"c:\laragon\www\spcmoi_local"),
                         "c--laragon-www-spcmoi-local")

    def test_manifest_roundtrip_and_missing(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "projects.json"
            self.assertEqual(Manifest.load(p).projects, [])
            m = Manifest([])
            m.upsert(Project("a", "https://x/a.git"))
            m.upsert(Project("a", "https://x/a2.git"))
            m.save(p)
            m2 = Manifest.load(p)
            self.assertEqual(len(m2.projects), 1)
            self.assertEqual(m2.get("a").remote, "https://x/a2.git")
            self.assertIsNone(m2.get("zzz"))

    def test_device_local_path_and_override(self):
        dev = Device(base_dir=r"C:\p", overrides={"crest": r"C:\laragon\www\Crest"})
        self.assertEqual(dev.local_path(Project("myapp")), r"C:\p\myapp")
        self.assertEqual(dev.local_path(Project("crest")), r"C:\laragon\www\Crest")

    def test_device_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "device.json"
            Device(r"C:\p", {"a": r"D:\a"}).save(p)
            dev = Device.load(p)
            self.assertEqual((dev.base_dir, dev.overrides), (r"C:\p", {"a": r"D:\a"}))

    def test_mapper_is_case_insensitive(self):
        m = Manifest([Project("crest")])
        dev = Device(r"C:\p", {"crest": r"C:\laragon\www\Crest"})
        mp = PathMapper(m, dev)
        self.assertEqual(mp.id_for_encoded("c--laragon-www-Crest"), "crest")
        self.assertEqual(mp.id_for_encoded("C--laragon-www-Crest"), "crest")
        self.assertEqual(mp.encoded_for_id("crest"), "C--laragon-www-Crest")
        self.assertIsNone(mp.id_for_encoded("unknown"))
        self.assertIsNone(mp.encoded_for_id("unknown"))


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m unittest tests.test_pathmap -v`
Expected: ImportError.

- [ ] **Step 3: Write the implementation** — `orca_sync/pathmap.py`

```python
"""Project identity: stable id <-> per-device local path <-> Claude's encoded folder."""
import json
import ntpath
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
        return self.overrides.get(project.id) or ntpath.join(self.base_dir, project.id)


class PathMapper:
    def __init__(self, manifest: Manifest, device: Device):
        self._by_enc: dict[str, str] = {}
        self._by_id: dict[str, str] = {}
        for pr in manifest.projects:
            enc = encode_path(device.local_path(pr))
            self._by_enc[enc.lower()] = pr.id
            self._by_id[pr.id] = enc

    def id_for_encoded(self, enc: str):
        return self._by_enc.get(enc.lower())

    def encoded_for_id(self, pid: str):
        return self._by_id.get(pid)
```

Note: `ntpath.join` is used (not `os.path`) so the tests behave identically on any OS; the tool is Windows-only anyway.

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m unittest tests.test_pathmap -v`
Expected: PASS (5 tests).

- [ ] **Step 5: Commit**

```bash
git add -A
git commit -m "feat: project manifest, device config and path mapper"
```

---

### Task 4: Three-way merge engine

**Files:**
- Create: `orca_sync/engine.py`, `tests/test_engine.py`

**Interfaces:**
- Consumes: `allowlist.is_allowed`, `allowlist.memory_match`, `secret_scan.scan_file`, `PathMapper.id_for_encoded`, `PathMapper.encoded_for_id`.
- Produces:
  - `Report` dataclass with lists `pushed`, `pulled`, `conflicts` (repo keys, `list[str]`) and `blocked` (`list[tuple[str, list[str]]]`).
  - `Engine(claude_home: Path, repo_dir: Path, state_path: Path, conflicts_dir: Path, mapper: PathMapper)` with `.run(dry_run: bool = False) -> Report` and `.save_state() -> None`. `run()` copies files but only stores the new state in memory; `save_state()` writes it (call only after a successful push).
  - Repo key layout: `files/<rel>` for allowlisted files, `memory/<project-id>/<rest>` for project memory.

- [ ] **Step 1: Write the failing test** — `tests/test_engine.py`

```python
import tempfile
import unittest
from pathlib import Path
from orca_sync.engine import Engine
from orca_sync.pathmap import Device, Manifest, PathMapper, Project, encode_path
from tests.helpers import write


class EngineTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        self.home = self.tmp / "claude"
        self.repo = self.tmp / "repo"
        self.home.mkdir()
        self.repo.mkdir()
        self.dev = Device(base_dir=r"C:\p")
        self.mapper = PathMapper(Manifest([Project("myapp")]), self.dev)

    def engine(self):
        return Engine(self.home, self.repo, self.tmp / "state.json",
                      self.tmp / "conflicts", self.mapper)

    def test_push_new_local_file(self):
        write(self.home / "skills/a/SKILL.md", "v1")
        e = self.engine()
        rep = e.run()
        self.assertEqual(rep.pushed, ["files/skills/a/SKILL.md"])
        self.assertEqual((self.repo / "files/skills/a/SKILL.md").read_text(), "v1")

    def test_pull_new_repo_file(self):
        write(self.repo / "files/agents/x.md", "hi")
        rep = self.engine().run()
        self.assertEqual(rep.pulled, ["files/agents/x.md"])
        self.assertEqual((self.home / "agents/x.md").read_text(), "hi")

    def test_ignores_non_allowlisted(self):
        write(self.home / ".credentials.json", "{}")
        write(self.home / "history.jsonl", "x")
        self.assertEqual(self.engine().run().pushed, [])

    def test_memory_is_mapped_by_project_id(self):
        enc = encode_path(r"C:\p\myapp")
        write(self.home / f"projects/{enc}/memory/MEMORY.md", "m")
        rep = self.engine().run()
        self.assertEqual(rep.pushed, ["memory/myapp/MEMORY.md"])

    def test_memory_for_unknown_project_is_skipped(self):
        write(self.home / "projects/other-folder/memory/MEMORY.md", "m")
        self.assertEqual(self.engine().run().pushed, [])

    def test_repo_memory_for_unknown_project_is_skipped(self):
        write(self.repo / "memory/nobody/MEMORY.md", "m")
        self.assertEqual(self.engine().run().pulled, [])

    def test_repo_traversal_key_is_ignored(self):
        write(self.repo / "files/skills/../../evil.md", "x")
        rep = self.engine().run()
        self.assertEqual(rep.pulled, [])

    def test_conflict_local_wins_and_repo_version_saved(self):
        write(self.home / "skills/a.md", "base")
        e = self.engine()
        e.run(); e.save_state()
        write(self.home / "skills/a.md", "local")
        write(self.repo / "files/skills/a.md", "remote")
        rep = self.engine().run()
        self.assertEqual(rep.conflicts, ["files/skills/a.md"])
        self.assertEqual((self.repo / "files/skills/a.md").read_text(), "local")
        saved = list((self.tmp / "conflicts").rglob("*"))
        self.assertTrue(any(p.is_file() and p.read_text() == "remote" for p in saved))

    def test_remote_change_pulls_when_local_unchanged(self):
        write(self.home / "skills/a.md", "base")
        e = self.engine()
        e.run(); e.save_state()
        write(self.repo / "files/skills/a.md", "remote")
        rep = self.engine().run()
        self.assertEqual(rep.pulled, ["files/skills/a.md"])
        self.assertEqual((self.home / "skills/a.md").read_text(), "remote")

    def test_secret_is_blocked(self):
        write(self.home / "skills/s.md", "-----BEGIN PRIVATE KEY-----")
        rep = self.engine().run()
        self.assertEqual(rep.pushed, [])
        self.assertEqual(rep.blocked, [("files/skills/s.md", ["private key"])])
        self.assertFalse((self.repo / "files/skills/s.md").exists())

    def test_dry_run_changes_nothing(self):
        write(self.home / "skills/a.md", "v1")
        write(self.repo / "files/agents/x.md", "hi")
        e = self.engine()
        rep = e.run(dry_run=True)
        self.assertEqual(rep.pushed, ["files/skills/a.md"])
        self.assertEqual(rep.pulled, ["files/agents/x.md"])
        self.assertFalse((self.repo / "files/skills/a.md").exists())
        self.assertFalse((self.home / "agents/x.md").exists())


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Create test helpers** — `tests/helpers.py` (needed by this and later tests; the git-based helpers are added in Task 5)

```python
from pathlib import Path


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
```

- [ ] **Step 3: Run test to verify it fails**

Run: `python -m unittest tests.test_engine -v`
Expected: ImportError (`orca_sync.engine`).

- [ ] **Step 4: Write the implementation** — `orca_sync/engine.py`

```python
"""Three-way file merge between ~/.claude (local) and the repo mirror."""
import hashlib
import json
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import allowlist
from .pathmap import PathMapper
from .secret_scan import scan_file


def sha(path):
    if path is None or not path.is_file():
        return None
    return hashlib.sha256(path.read_bytes()).hexdigest()


@dataclass
class Report:
    pushed: list = field(default_factory=list)
    pulled: list = field(default_factory=list)
    conflicts: list = field(default_factory=list)
    blocked: list = field(default_factory=list)


class Engine:
    def __init__(self, claude_home: Path, repo_dir: Path, state_path: Path,
                 conflicts_dir: Path, mapper: PathMapper):
        self.home = Path(claude_home)
        self.repo = Path(repo_dir)
        self.state_path = Path(state_path)
        self.conflicts_dir = Path(conflicts_dir)
        self.mapper = mapper
        self._pending_state: dict = {}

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
        return out

    def _repo_keys(self) -> set:
        keys = set()
        for top in ("files", "memory"):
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

    def run(self, dry_run: bool = False) -> Report:
        state = self._load_state()
        local = self._local_keys()
        rep = Report()
        for key in sorted(set(local) | self._repo_keys()):
            repo_path = self.repo / key
            lp = local.get(key)
            if lp is None:
                rel = self._key_to_local(key)
                if rel is None:
                    continue
                lp = self.home / rel
            l, r, b = sha(lp), sha(repo_path), state.get(key)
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
                findings = scan_file(lp)
                if findings:
                    rep.blocked.append((key, findings))
                    continue
                rep.pushed.append(key)
                if not dry_run:
                    self._copy(lp, repo_path)
                    state[key] = l
            else:
                rep.pulled.append(key)
                if not dry_run:
                    self._copy(repo_path, lp)
                    state[key] = r
        if not dry_run:
            self._pending_state = state
        return rep
```

Notes for the implementer: a conflict is also appended to `pushed` (it does push local). Keys with `..` segments are rejected because `_key_to_local` re-checks `allowlist.is_allowed`.

- [ ] **Step 5: Run test to verify it passes**

Run: `python -m unittest tests.test_engine -v`
Expected: PASS (11 tests). If `test_repo_traversal_key_is_ignored` fails because Windows normalizes the `..` when writing the fixture, delete that test (the allowlist test for `..` already covers it).

- [ ] **Step 6: Commit**

```bash
git add -A
git commit -m "feat: three-way merge engine with conflict and secret handling"
```

---

### Task 5: Git operations and `sync_once` (two-device integration)

**Files:**
- Create: `orca_sync/gitops.py`, `orca_sync/sync.py`, `tests/test_sync.py`
- Modify: `tests/helpers.py` (add `make_remote`, `make_device`)

**Interfaces:**
- Consumes: `Engine`, `Report`, `Manifest`, `Device`, `PathMapper`, `Project`.
- Produces:
  - `gitops.clone_or_init(remote: str, repo: Path, branch="main") -> None`
  - `gitops.fetch_reset(repo: Path, branch="main") -> None`
  - `gitops.commit_push(repo: Path, message: str, branch="main") -> bool` — `True` if something was committed and pushed, `False` if nothing to commit; raises `gitops.PushRejected` if the push fails.
  - `gitops.assert_private(remote: str) -> None` — raises `RuntimeError` if not verifiably private (local paths are accepted).
  - `sync.Paths(claude_home: Path, root: Path)` dataclass with properties `repo`, `state`, `conflicts`, `device`, `manifest` (= `repo/"projects.json"`).
  - `sync.init_repo(paths, remote, base_dir, check_private=True) -> None`
  - `sync.add_project(paths, project: Project, local_path: str | None = None) -> None` (publishes immediately)
  - `sync.sync_once(paths, dry_run=False) -> Report`
  - `sync.bootstrap(paths) -> list[str]` (ids of newly cloned projects)

- [ ] **Step 1: Add test helpers** — append to `tests/helpers.py`

```python
import subprocess

from orca_sync.sync import Paths, init_repo


def git(*args, cwd=None) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def make_remote(tmp: Path) -> str:
    remote = tmp / "remote.git"
    git("init", "--bare", "-b", "main", str(remote))
    return str(remote)


def make_device(tmp: Path, name: str, remote: str) -> Paths:
    home = tmp / name / "claude"
    root = tmp / name / "orca-sync"
    home.mkdir(parents=True)
    root.mkdir(parents=True)
    paths = Paths(claude_home=home, root=root)
    init_repo(paths, remote, base_dir=str(tmp / name / "projects"), check_private=False)
    return paths
```

- [ ] **Step 2: Write the failing test** — `tests/test_sync.py`

```python
import tempfile
import unittest
from pathlib import Path
from orca_sync.pathmap import Project, encode_path
from orca_sync.sync import add_project, bootstrap, sync_once
from tests.helpers import git, make_device, make_remote, write


class TwoDeviceTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        self.remote = make_remote(self.tmp)
        self.a = make_device(self.tmp, "a", self.remote)
        self.b = make_device(self.tmp, "b", self.remote)

    def test_skill_roundtrip_between_devices(self):
        write(self.a.claude_home / "skills/foo/SKILL.md", "v1")
        sync_once(self.a)
        sync_once(self.b)
        self.assertEqual((self.b.claude_home / "skills/foo/SKILL.md").read_text(), "v1")
        write(self.b.claude_home / "skills/foo/SKILL.md", "v2")
        sync_once(self.b)
        sync_once(self.a)
        self.assertEqual((self.a.claude_home / "skills/foo/SKILL.md").read_text(), "v2")

    def test_memory_follows_project_id_across_different_paths(self):
        add_project(self.a, Project("myapp"))
        enc_a = encode_path(Path(self.a.root).parent / "projects" / "myapp")
        write(self.a.claude_home / f"projects/{enc_a}/memory/MEMORY.md", "note")
        sync_once(self.a)
        sync_once(self.b)
        enc_b = encode_path(str(self.tmp / "b" / "projects") + "\\myapp")
        got = self.b.claude_home / f"projects/{enc_b}/memory/MEMORY.md"
        self.assertEqual(got.read_text(), "note")

    def test_conflict_local_wins_and_other_device_converges(self):
        write(self.a.claude_home / "skills/x.md", "base")
        sync_once(self.a)
        sync_once(self.b)
        write(self.a.claude_home / "skills/x.md", "from-a")
        write(self.b.claude_home / "skills/x.md", "from-b")
        sync_once(self.a)
        rep = sync_once(self.b)
        self.assertEqual(rep.conflicts, ["files/skills/x.md"])
        sync_once(self.a)
        self.assertEqual((self.a.claude_home / "skills/x.md").read_text(), "from-b")

    def test_secret_never_reaches_remote(self):
        write(self.a.claude_home / "skills/s.md", "-----BEGIN RSA PRIVATE KEY-----")
        rep = sync_once(self.a)
        self.assertEqual(len(rep.blocked), 1)
        sync_once(self.b)
        self.assertFalse((self.b.claude_home / "skills/s.md").exists())

    def test_bootstrap_clones_missing_projects(self):
        src = self.tmp / "src.git"
        git("init", "--bare", "-b", "main", str(src))
        seed = self.tmp / "seed"
        git("clone", str(src), str(seed))
        write(seed / "README.md", "hi")
        git("-C", str(seed), "add", "-A")
        git("-C", str(seed), "-c", "user.name=t", "-c", "user.email=t@t",
            "commit", "-m", "init")
        git("-C", str(seed), "push", "origin", "HEAD:main")
        add_project(self.a, Project("app", remote=str(src)))
        cloned = bootstrap(self.b)
        self.assertEqual(cloned, ["app"])
        self.assertTrue((self.tmp / "b" / "projects" / "app" / "README.md").exists())
        self.assertEqual(bootstrap(self.b), [])

    def test_dry_run_writes_nothing(self):
        write(self.a.claude_home / "skills/a.md", "v1")
        rep = sync_once(self.a, dry_run=True)
        self.assertEqual(rep.pushed, ["files/skills/a.md"])
        sync_once(self.b)
        self.assertFalse((self.b.claude_home / "skills/a.md").exists())


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 3: Run test to verify it fails**

Run: `python -m unittest tests.test_sync -v`
Expected: ImportError (`orca_sync.sync`).

- [ ] **Step 4: Write `orca_sync/gitops.py`**

```python
"""Thin wrappers over git and gh."""
import subprocess
from pathlib import Path

IDENT = ["-c", "user.name=orca-sync", "-c", "user.email=orca-sync@localhost"]


class PushRejected(RuntimeError):
    pass


def _git(repo, *args, check=True):
    return subprocess.run(["git", "-C", str(repo), *args],
                          capture_output=True, text=True, check=check)


def clone_or_init(remote: str, repo: Path, branch: str = "main") -> None:
    repo = Path(repo)
    if (repo / ".git").exists():
        return
    repo.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "clone", remote, str(repo)], check=True, capture_output=True, text=True)
    _git(repo, "checkout", "-B", branch)


def fetch_reset(repo: Path, branch: str = "main") -> None:
    """The clone is a staging mirror: always match origin exactly."""
    _git(repo, "fetch", "origin", check=False)
    if _git(repo, "rev-parse", "--verify", f"origin/{branch}", check=False).returncode == 0:
        _git(repo, "reset", "--hard", f"origin/{branch}")


def commit_push(repo: Path, message: str, branch: str = "main") -> bool:
    _git(repo, "add", "-A")
    if not _git(repo, "status", "--porcelain").stdout.strip():
        return False
    _git(repo, *IDENT, "commit", "-m", message)
    r = _git(repo, "push", "-u", "origin", branch, check=False)
    if r.returncode != 0:
        raise PushRejected(r.stderr.strip())
    return True


def assert_private(remote: str) -> None:
    if Path(remote).exists():  # local path (tests, bare repos)
        return
    try:
        r = subprocess.run(
            ["gh", "repo", "view", remote, "--json", "isPrivate", "-q", ".isPrivate"],
            capture_output=True, text=True)
    except FileNotFoundError:
        raise RuntimeError("gh CLI not found; cannot verify the repo is private "
                           "(install gh or pass --skip-private-check)")
    if r.returncode != 0:
        raise RuntimeError(f"could not verify repo privacy: {r.stderr.strip()}")
    if r.stdout.strip() != "true":
        raise RuntimeError("refusing to use a public repo; make it private first")
```

- [ ] **Step 5: Write `orca_sync/sync.py`**

```python
"""Orchestration: fetch -> merge -> commit -> push, plus new-device bootstrap."""
import subprocess
from dataclasses import dataclass
from pathlib import Path

from . import gitops
from .engine import Engine, Report
from .pathmap import Device, Manifest, PathMapper, Project

BRANCH = "main"


@dataclass
class Paths:
    claude_home: Path
    root: Path

    def __post_init__(self):
        self.claude_home = Path(self.claude_home)
        self.root = Path(self.root)

    @property
    def repo(self) -> Path: return self.root / "repo"
    @property
    def state(self) -> Path: return self.root / "state.json"
    @property
    def conflicts(self) -> Path: return self.root / "conflicts"
    @property
    def device(self) -> Path: return self.root / "device.json"
    @property
    def manifest(self) -> Path: return self.repo / "projects.json"


def init_repo(paths: Paths, remote: str, base_dir: str, check_private: bool = True) -> None:
    if check_private:
        gitops.assert_private(remote)
    paths.root.mkdir(parents=True, exist_ok=True)
    gitops.clone_or_init(remote, paths.repo, BRANCH)
    if not paths.device.exists():
        Device(base_dir=base_dir).save(paths.device)


def add_project(paths: Paths, project: Project, local_path: str | None = None) -> None:
    gitops.fetch_reset(paths.repo, BRANCH)
    manifest = Manifest.load(paths.manifest)
    manifest.upsert(project)
    manifest.save(paths.manifest)
    if local_path:
        device = Device.load(paths.device)
        device.overrides[project.id] = local_path
        device.save(paths.device)
    gitops.commit_push(paths.repo, f"manifest: add {project.id}", BRANCH)


def sync_once(paths: Paths, dry_run: bool = False) -> Report:
    last_error = None
    for _ in range(2):
        gitops.fetch_reset(paths.repo, BRANCH)
        mapper = PathMapper(Manifest.load(paths.manifest), Device.load(paths.device))
        engine = Engine(paths.claude_home, paths.repo, paths.state, paths.conflicts, mapper)
        report = engine.run(dry_run=dry_run)
        if dry_run:
            return report
        try:
            gitops.commit_push(paths.repo, "sync", BRANCH)
        except gitops.PushRejected as e:
            last_error = e
            continue
        engine.save_state()
        return report
    raise last_error


def bootstrap(paths: Paths) -> list[str]:
    """Sync, clone any project from the manifest that is missing locally, sync again."""
    sync_once(paths)
    manifest = Manifest.load(paths.manifest)
    device = Device.load(paths.device)
    cloned = []
    for pr in manifest.projects:
        target = Path(device.local_path(pr))
        if pr.remote and not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            subprocess.run(["git", "clone", "--branch", pr.branch, pr.remote, str(target)],
                           check=True, capture_output=True, text=True)
            cloned.append(pr.id)
    if cloned:
        sync_once(paths)
    return cloned
```

- [ ] **Step 6: Run test to verify it passes**

Run: `python -m unittest discover -s tests -v`
Expected: all tests PASS. Likely snag: in `test_memory_follows_project_id_across_different_paths`, `encode_path` of A's path must use the same string form as `Device.local_path` (`ntpath.join(base_dir, id)`); because `encode_path` replaces every non-alphanumeric with `-`, forward vs back slashes give identical results, so it should pass as written.

- [ ] **Step 7: Commit**

```bash
git add -A
git commit -m "feat: git sync orchestration, add_project and bootstrap"
```

---

### Task 6: CLI, README and manual smoke test

**Files:**
- Create: `orca_sync/cli.py`, `README.md`

**Interfaces:**
- Consumes: everything in `sync.py`, `pathmap.Project`.
- Produces: `cli.main(argv: list[str] | None = None) -> int`. Commands:
  - `init --remote URL [--base-dir DIR] [--skip-private-check]`
  - `add-project ID [--path DIR] [--remote URL] [--branch B]` (remote auto-detected from `git remote get-url origin` in `--path` when omitted)
  - `sync [--dry-run]`
  - `bootstrap`
  - Global: `--claude-home` (default `~/.claude`), `--root` (default `~/.orca-sync`).

- [ ] **Step 1: Write `orca_sync/cli.py`**

```python
import argparse
import subprocess
import sys
from pathlib import Path

from .pathmap import Project
from .sync import Paths, add_project, bootstrap, init_repo, sync_once


def _detect_remote(path: str) -> str:
    r = subprocess.run(["git", "-C", path, "remote", "get-url", "origin"],
                       capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else ""


def _print_report(rep, dry_run: bool) -> None:
    tag = "[dry-run] " if dry_run else ""
    print(f"{tag}pushed {len(rep.pushed)}, pulled {len(rep.pulled)}, "
          f"conflicts {len(rep.conflicts)}, blocked {len(rep.blocked)}")
    for key in rep.conflicts:
        print(f"  conflict (local kept, other version saved to conflicts dir): {key}")
    for key, why in rep.blocked:
        print(f"  BLOCKED (looks like a secret: {', '.join(why)}): {key}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="orca_sync")
    ap.add_argument("--claude-home", default=str(Path.home() / ".claude"))
    ap.add_argument("--root", default=str(Path.home() / ".orca-sync"))
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("init")
    p.add_argument("--remote", required=True)
    p.add_argument("--base-dir", default=str(Path.home() / "orca" / "projects"))
    p.add_argument("--skip-private-check", action="store_true")

    p = sub.add_parser("add-project")
    p.add_argument("id")
    p.add_argument("--path")
    p.add_argument("--remote")
    p.add_argument("--branch", default="main")

    p = sub.add_parser("sync")
    p.add_argument("--dry-run", action="store_true")

    sub.add_parser("bootstrap")

    a = ap.parse_args(argv)
    paths = Paths(Path(a.claude_home), Path(a.root))
    try:
        if a.cmd == "init":
            init_repo(paths, a.remote, a.base_dir, check_private=not a.skip_private_check)
            print(f"initialised {paths.root}")
        elif a.cmd == "add-project":
            remote = a.remote or (_detect_remote(a.path) if a.path else "")
            add_project(paths, Project(a.id, remote, a.branch), a.path)
            print(f"added {a.id} (remote: {remote or 'none'})")
        elif a.cmd == "sync":
            _print_report(sync_once(paths, dry_run=a.dry_run), a.dry_run)
        elif a.cmd == "bootstrap":
            cloned = bootstrap(paths)
            print("cloned: " + (", ".join(cloned) or "nothing new"))
    except (RuntimeError, subprocess.CalledProcessError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0
```

- [ ] **Step 2: Write `README.md`**

````markdown
# orca-sync

Sync Claude skills, agents, commands, CLAUDE.md, keybindings and per-project memory
between Windows devices through a **private** GitHub repo, and re-create your project
list on a new device. Settings are left to Orca's own cloud-linked profile.
Sessions are not synced yet (planned as a follow-up).

## First device
```
gh repo create orca-sync-config --private
python -m orca_sync init --remote https://github.com/<you>/orca-sync-config.git
python -m orca_sync add-project myapp --path C:\Users\<you>\orca\projects\myapp
python -m orca_sync sync --dry-run
python -m orca_sync sync
```

## New device
```
git clone <this repo> && cd orca-sync
python -m orca_sync init --remote https://github.com/<you>/orca-sync-config.git
python -m orca_sync bootstrap
```
Projects live under `--base-dir` (default `~\orca\projects`) unless `device.json` has an override.

## Notes
- Only an allowlist is synced; credentials/keys are never included, and a secret scan blocks pushes.
- Deleted files are not propagated yet. Conflicts: local wins, other version kept in `~\.orca-sync\conflicts`.
- Tests: `python -m unittest discover -s tests -v`
````

- [ ] **Step 3: Run full test suite**

Run: `python -m unittest discover -s tests -v`
Expected: all PASS.

- [ ] **Step 4: Manual smoke test against a throwaway remote (no real data touched)**

```bash
cd /c/Users/COMPUTER/orca/projects/orca-sync
SMOKE=$(mktemp -d)
git init --bare -b main "$SMOKE/remote.git"
mkdir -p "$SMOKE/claude/skills/demo"; echo "# demo" > "$SMOKE/claude/skills/demo/SKILL.md"
python -m orca_sync --claude-home "$SMOKE/claude" --root "$SMOKE/root" init --remote "$SMOKE/remote.git" --skip-private-check
python -m orca_sync --claude-home "$SMOKE/claude" --root "$SMOKE/root" sync --dry-run
python -m orca_sync --claude-home "$SMOKE/claude" --root "$SMOKE/root" sync
```
Expected: `pushed 1, pulled 0, conflicts 0, blocked 0` on the dry run and the real run, and `git -C "$SMOKE/remote.git" log --oneline` shows a `sync` commit.

- [ ] **Step 5: Dry-run against the real `~/.claude` (read-only, then stop for user review)**

Create the private GitHub repo only after the user confirms. Until then run only against the throwaway remote above plus:
```bash
python -m orca_sync --root "$SMOKE/root" sync --dry-run
```
Expected: a list count of what *would* be pushed from the real `~/.claude`; review that nothing unexpected (and no `BLOCKED` entries you don't understand) appears before the first real sync.

- [ ] **Step 6: Commit**

```bash
git add -A
git commit -m "feat: CLI and README"
```

---

## Self-Review (spec coverage)

- Layer 0 (Orca built-in sync): intentionally not built; README states it. Open question 1 remains a manual check.
- Layer 1 config sync: Tasks 1, 4, 5. Plugin manifests deferred and recorded in the spec (Task 1).
- Layer 2 manifest + bootstrap: Tasks 3, 5, 6 (registering projects inside Orca's own project list is not done; open question 2).
- Safety rules: allowlist (T1), secret scan (T2, T4), private check (T5 `assert_private`, T6 `init`), dry-run (T4–T6). "Don't touch a file Claude has open for writing" is not implemented; the session layer plan will cover it because it only matters for live JSONL files.
- Conflict policy from spec ("losing version kept") — T4.
- Layers 3 and 4 — separate plan.
