# orca-sync: Multi-Agent Support Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Sync configuration for any AI agent through a registry (built in: Codex, OpenCode; user-extensible), sync Codex sessions between devices, and record whether OpenCode sessions can be synced safely.

**Architecture:** The config engine gains a list of `AgentSpec`s (home folder, allow/deny globs, optional text transforms) next to the existing hard-wired Claude rules; their files live in the repo under `agents/<id>/...`. Session sync becomes adapter-driven: a `SessionAdapter` per agent (Claude = existing behaviour moved behind the interface, Codex = new) feeds one generic exporter and importer that share the exchange layout `exchange/<device>/<agent>/<project>/<relative path>`.

**Tech Stack:** Python 3.12 stdlib only, `unittest`, git, Syncthing (user-installed).

**Spec:** `docs/superpowers/specs/2026-12-01-multi-agent-design.md`. Builds on all earlier code (`engine.py`, `pathmap.py`, `sync.py`, `sessions/*`, `cli.py`, `doctor.py`).

## Global Constraints

- Stdlib only; Python 3.12; Windows, macOS and Linux (existing CI matrix).
- **Claude behaviour must not change.** All 78 existing tests stay green, apart from the exchange-layout path updates listed in Task 4 (no session was ever exported yet, so there is no migration).
- Repo layout: Claude keys stay `files/<rel>` and `memory/<project-id>/...`; every other agent uses `agents/<agent-id>/<rel>`.
- Global deny list applies to every agent and cannot be overridden by an allow rule: directory names `.git node_modules __pycache__ cache tmp .tmp logs sessions archived_sessions .sandbox .sandbox-bin .sandbox-secrets`; file names `auth.json auth*.json *oauth* *token* *secret* *credential* *.key *.pem *.sqlite* *.db *.db-* *.log`.
- Never read, copy or open for writing any agent's SQLite file (including `opencode.db`).
- Agent ids match `[a-z0-9_-]+`; `claude` is reserved.
- Import never deletes or truncates a local file; 30-second quiet period on live files; every operation supports `--dry-run`.
- Tests that could touch real agent folders must pass explicit temp paths; `Paths.agents` defaults to `[]` and `Paths.session_agents` to `("claude",)`, so existing tests never see `~/.codex`.
- Run tests with: `python -m unittest discover -s tests -v`

---

## File Structure

```
orca_sync/
  agents/
    __init__.py        # empty
    spec.py            # AgentSpec, glob_to_regex, global deny, load_specs
    builtin.py         # BUILTIN specs: codex, opencode
    transforms.py      # projects-table transform, TRANSFORMS registry
  engine.py            # MODIFY (full replacement): multi-agent keys + transforms
  sync.py              # MODIFY: Paths fields; sync_once passes agents
  sessions/
    adapters.py        # NEW: SessionRef, Discovery, ClaudeSessions, CodexSessions
    export.py          # MODIFY (full replacement): export_all + export_sessions wrapper
    importer.py        # MODIFY (full replacement): import_all + import_sessions wrapper
    run.py             # MODIFY: build adapters
  doctor.py            # MODIFY
  cli.py               # MODIFY (full replacement)
tests/
  test_agent_spec.py
  test_transforms.py
  test_engine_agents.py
  test_multi_agent_sync.py
  test_codex_sessions.py
  test_export.py, test_importer.py   # MODIFY: new exchange layout
docs/superpowers/notes/opencode-sessions.md   # NEW (Task 7)
README.md              # MODIFY
```

---

### Task 1: Agent registry

**Files:**
- Create: `orca_sync/agents/__init__.py` (empty), `orca_sync/agents/spec.py`, `orca_sync/agents/builtin.py`, `tests/test_agent_spec.py`

**Interfaces:**
- Produces:
  - `glob_to_regex(pattern: str) -> re.Pattern` (`**` any depth incl. `/`, `*` within a segment, `?` one char).
  - `AgentSpec(id: str, home: str, allow: list[str] = [], deny: list[str] = [], transform: dict[str, str] = {})` with `.home_path() -> Path`, `.matches(rel: str) -> bool`, `.transform_for(rel: str) -> str | None`, `.iter_rel_files() -> Iterator[str]` (posix relative paths of syncable files, pruning denied directories).
  - `builtin.BUILTIN: dict[str, AgentSpec]` (`codex`, `opencode`).
  - `spec.load_specs(user_file: Path | None = None) -> list[AgentSpec]` (built-ins plus/overridden by `{"agents": {"<id>": {"home", "allow", "deny", "transform"}}}`; `claude` is ignored; invalid id or JSON → `RuntimeError`).

- [ ] **Step 1: Write the failing test** — `tests/test_agent_spec.py`

```python
import json
import tempfile
import unittest
from pathlib import Path
from orca_sync.agents.spec import AgentSpec, glob_to_regex, load_specs


class GlobTests(unittest.TestCase):
    def test_globs(self):
        self.assertTrue(glob_to_regex("skills/**").match("skills/a/b/SKILL.md"))
        self.assertFalse(glob_to_regex("skills/**").match("other/a.md"))
        self.assertTrue(glob_to_regex("*.md").match("a.md"))
        self.assertFalse(glob_to_regex("*.md").match("sub/a.md"))
        self.assertTrue(glob_to_regex("**/x.md").match("x.md"))
        self.assertTrue(glob_to_regex("**/x.md").match("a/b/x.md"))
        self.assertTrue(glob_to_regex("a?.md").match("ab.md"))


class SpecTests(unittest.TestCase):
    def spec(self, **kw):
        return AgentSpec("x", "~/.x", **kw)

    def test_allow_and_deny(self):
        s = self.spec(allow=["skills/**", "AGENTS.md"], deny=["skills/.system/**"])
        self.assertTrue(s.matches("skills/a/SKILL.md"))
        self.assertTrue(s.matches("AGENTS.md"))
        self.assertFalse(s.matches("skills/.system/x.md"))
        self.assertFalse(s.matches("other.txt"))

    def test_global_deny_beats_allow(self):
        s = self.spec(allow=["**"])
        for rel in ["auth.json", "skills/token-notes.md", "sessions/a.jsonl",
                    "node_modules/p/i.js", "state_5.sqlite", "x.sqlite-wal",
                    "logs/a.txt", "sub/cache/x", "a/.sandbox-secrets/k", "key.pem",
                    "opencode.db", "my.log", "oauth_client.json"]:
            self.assertFalse(s.matches(rel), rel)
        self.assertTrue(s.matches("skills/ok/SKILL.md"))

    def test_traversal_and_absolute_rejected(self):
        s = self.spec(allow=["**"])
        for rel in ["../x", "a/../b", "/etc/passwd", "a\\b"]:
            self.assertFalse(s.matches(rel), rel)

    def test_transform_for(self):
        s = self.spec(allow=["config.toml"], transform={"config.toml": "projects-table"})
        self.assertEqual(s.transform_for("config.toml"), "projects-table")
        self.assertIsNone(s.transform_for("other"))

    def test_iter_rel_files_prunes_denied_dirs(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            for rel in ["skills/a/SKILL.md", "node_modules/p/i.js", "sessions/s.jsonl",
                        "auth.json", "AGENTS.md"]:
                (d / rel).parent.mkdir(parents=True, exist_ok=True)
                (d / rel).write_text("x", encoding="utf-8")
            s = AgentSpec("x", str(d), allow=["**"])
            self.assertEqual(sorted(s.iter_rel_files()), ["AGENTS.md", "skills/a/SKILL.md"])

    def test_missing_home_yields_nothing(self):
        self.assertEqual(list(AgentSpec("x", "/definitely/not/here", allow=["**"]).iter_rel_files()), [])


class LoadSpecsTests(unittest.TestCase):
    def test_builtins(self):
        ids = {s.id for s in load_specs(None)}
        self.assertEqual(ids, {"codex", "opencode"})

    def test_user_file_adds_and_overrides(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "agents.json"
            f.write_text(json.dumps({"agents": {
                "aider": {"home": "~/.aider", "allow": ["*.conf.yml"]},
                "codex": {"home": "~/custom-codex", "allow": ["AGENTS.md"]},
                "claude": {"home": "~/nope", "allow": ["**"]},
            }}), encoding="utf-8")
            specs = {s.id: s for s in load_specs(f)}
            self.assertEqual(set(specs), {"codex", "opencode", "aider"})
            self.assertEqual(specs["codex"].home, "~/custom-codex")
            self.assertEqual(specs["aider"].allow, ["*.conf.yml"])

    def test_bad_input(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "agents.json"
            f.write_text("{not json", encoding="utf-8")
            with self.assertRaises(RuntimeError):
                load_specs(f)
            f.write_text(json.dumps({"agents": {"Bad Id": {"home": "~", "allow": []}}}), encoding="utf-8")
            with self.assertRaises(RuntimeError):
                load_specs(f)


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m unittest tests.test_agent_spec -v`
Expected: ImportError (`orca_sync.agents`).

- [ ] **Step 3: Write the implementation**

`orca_sync/agents/__init__.py`: empty file.

`orca_sync/agents/spec.py`:
```python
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
```

`orca_sync/agents/builtin.py`:
```python
from .spec import AgentSpec

BUILTIN = {
    "codex": AgentSpec(
        "codex", "~/.codex",
        allow=["skills/**", "AGENTS.md", "prompts/**", "config.toml"],
        deny=["skills/.system/**"],
        transform={"config.toml": "projects-table"}),
    "opencode": AgentSpec(
        "opencode", "~/.config/opencode",
        allow=["opencode.jsonc", "tui.json", "cli.json", "package.json", "plugins/**"]),
}
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m unittest tests.test_agent_spec -v`
Expected: PASS (11 tests).

- [ ] **Step 5: Commit**

```bash
git add -A
git commit -m "feat: agent registry with global deny list"
```

---

### Task 2: `projects-table` TOML transform

**Files:**
- Create: `orca_sync/agents/transforms.py`, `tests/test_transforms.py`

**Interfaces:**
- Produces: `Transform(push: Callable[[bytes], bytes], pull: Callable[[bytes, bytes | None], bytes])` (frozen dataclass); `TRANSFORMS: dict[str, Transform]` containing `"projects-table"`. `push(local_bytes)` removes every `[projects]` / `[projects.*]` table and canonicalises trailing whitespace; `pull(remote_bytes, local_bytes_or_None)` returns the remote's non-project text followed by the local file's own project tables. Both raise `ValueError` on an unparseable table header. Stability guarantee: `push(pull(r, l)) == push(r)` for any parseable `r`, `l`.

- [ ] **Step 1: Write the failing test** — `tests/test_transforms.py`

```python
import unittest
from orca_sync.agents.transforms import TRANSFORMS

T = TRANSFORMS["projects-table"]

LOCAL = (
    'model = "gpt-5"\n'
    "\n"
    "[projects.'c:\\laragon\\www\\lms']\n"
    'trust_level = "trusted"\n'
    "\n"
    "[tui]\n"
    "theme = 'dark'\n"
    "\n"
    "[projects.'c:\\laragon\\www\\app']\n"
    'trust_level = "untrusted"\n'
).encode("utf-8")


class TransformTests(unittest.TestCase):
    def test_push_drops_project_tables_only(self):
        out = T.push(LOCAL).decode("utf-8")
        self.assertIn('model = "gpt-5"', out)
        self.assertIn("[tui]", out)
        self.assertNotIn("projects", out)
        self.assertNotIn("trust_level", out)
        self.assertTrue(out.endswith("\n") and not out.endswith("\n\n"))

    def test_pull_keeps_local_project_tables(self):
        remote = T.push(LOCAL).replace(b"gpt-5", b"gpt-6")
        local = (
            'model = "gpt-5"\n\n'
            "[projects.'/home/me/x']\n"
            'trust_level = "trusted"\n'
        ).encode("utf-8")
        merged = T.pull(remote, local).decode("utf-8")
        self.assertIn('model = "gpt-6"', merged)
        self.assertIn("[tui]", merged)
        self.assertIn("[projects.'/home/me/x']", merged)
        self.assertNotIn("laragon", merged)

    def test_pull_without_local_file(self):
        remote = T.push(LOCAL)
        self.assertEqual(T.pull(remote, None), remote)

    def test_push_of_pull_is_stable(self):
        remote = T.push(LOCAL)
        for local in (LOCAL, None, b'[projects."/a"]\nx = 1\n', b""):
            self.assertEqual(T.push(T.pull(remote, local)), remote)

    def test_empty_and_projects_only(self):
        self.assertEqual(T.push(b""), b"")
        self.assertEqual(T.push(b"[projects.'a']\nx = 1\n"), b"")

    def test_unparseable_header_raises(self):
        with self.assertRaises(ValueError):
            T.push(b"[broken\nx = 1\n")

    def test_invalid_utf8_raises_value_error(self):
        with self.assertRaises(ValueError):
            T.push(b"\xff\xfe\x00bad")


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m unittest tests.test_transforms -v`
Expected: ImportError.

- [ ] **Step 3: Write the implementation** — `orca_sync/agents/transforms.py`

```python
"""Per-file text transforms applied when syncing machine-specific config files."""
from dataclasses import dataclass
from typing import Callable, Optional


@dataclass(frozen=True)
class Transform:
    push: Callable[[bytes], bytes]
    pull: Callable[[bytes, Optional[bytes]], bytes]


def _header_name(line: str):
    s = line.strip()
    if not s.startswith("["):
        return None
    end = s.rfind("]")
    if end < 1:
        raise ValueError(f"unparseable TOML table header: {s!r}")
    return s[: end + 1].lstrip("[").rstrip("]").strip()


def _split_blocks(text: str):
    blocks, name, buf = [], None, []
    for line in text.splitlines(keepends=True):
        header = _header_name(line)
        if header is not None:
            blocks.append((name, "".join(buf)))
            name, buf = header, [line]
        else:
            buf.append(line)
    blocks.append((name, "".join(buf)))
    return [b for b in blocks if b[1]]


def _is_project(name) -> bool:
    return name is not None and (name == "projects" or name.startswith("projects."))


def _canon(text: str) -> str:
    text = text.rstrip()
    return text + "\n" if text else ""


def _projects_push(data: bytes) -> bytes:
    text = data.decode("utf-8")
    return _canon("".join(t for n, t in _split_blocks(text) if not _is_project(n))).encode("utf-8")


def _projects_pull(remote: bytes, local: Optional[bytes]) -> bytes:
    base = _projects_push(remote).decode("utf-8")
    keep = ""
    if local:
        keep = _canon("".join(t for n, t in _split_blocks(local.decode("utf-8"))
                              if _is_project(n)))
    if base and keep:
        return (base + "\n" + keep).encode("utf-8")
    return (base + keep).encode("utf-8")


TRANSFORMS = {"projects-table": Transform(_projects_push, _projects_pull)}
```
`UnicodeDecodeError` is a subclass of `ValueError`, which is how invalid UTF-8 is reported.

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m unittest tests.test_transforms -v`
Expected: PASS (7 tests).

- [ ] **Step 5: Commit**

```bash
git add -A
git commit -m "feat: projects-table TOML transform"
```

---

### Task 3: Multi-agent config engine

**Files:**
- Modify (full replacement): `orca_sync/engine.py`
- Modify: `orca_sync/sync.py` (`Paths` fields, `sync_once`)
- Create: `tests/test_engine_agents.py`, `tests/test_multi_agent_sync.py`

**Interfaces:**
- Consumes: `AgentSpec` (`home_path`, `matches`, `transform_for`, `iter_rel_files`), `TRANSFORMS`.
- Produces: `Engine(claude_home, repo_dir, state_path, conflicts_dir, mapper, agents=())` (new optional arg); repo keys `agents/<id>/<rel>` for non-Claude agents; `Paths.agents: list` (default `[]`).
  Report semantics unchanged; a file whose transform fails is reported in `Report.blocked` as `(key, ["unparseable"])`.

- [ ] **Step 1: Write the failing tests**

`tests/test_engine_agents.py`:
```python
import tempfile
import unittest
from pathlib import Path
from orca_sync.agents.spec import AgentSpec
from orca_sync.engine import Engine
from orca_sync.pathmap import Device, Manifest, PathMapper
from tests.helpers import write

TOML_A = ('model = "gpt-5"\n\n[projects.\'c:\\a\']\ntrust_level = "trusted"\n\n'
          '[tui]\ntheme = "dark"\n')


class AgentEngineTests(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.tmp = Path(self._t.name)
        self.addCleanup(self._t.cleanup)
        self.home = self.tmp / "claude"
        self.codex = self.tmp / "codex"
        self.repo = self.tmp / "repo"
        for d in (self.home, self.codex, self.repo):
            d.mkdir()
        self.spec = AgentSpec("codex", str(self.codex),
                              allow=["skills/**", "AGENTS.md", "config.toml"],
                              transform={"config.toml": "projects-table"})
        self.mapper = PathMapper(Manifest([]), Device("x"))

    def engine(self):
        return Engine(self.home, self.repo, self.tmp / "state.json", self.tmp / "conflicts",
                      self.mapper, agents=[self.spec])

    def test_push_uses_agent_key_layout(self):
        write(self.codex / "skills/s/SKILL.md", "v1")
        write(self.codex / "AGENTS.md", "rules")
        rep = self.engine().run()
        self.assertEqual(sorted(rep.pushed), ["agents/codex/AGENTS.md", "agents/codex/skills/s/SKILL.md"])
        self.assertEqual((self.repo / "agents/codex/AGENTS.md").read_text(), "rules")

    def test_denied_files_are_ignored(self):
        write(self.codex / "auth.json", "{}")
        write(self.codex / "sessions/a.jsonl", "x")
        write(self.codex / "state_5.sqlite", "x")
        write(self.codex / "other.txt", "x")
        self.assertEqual(self.engine().run().pushed, [])

    def test_pull_creates_files_for_agent(self):
        write(self.repo / "agents/codex/skills/n/SKILL.md", "hi")
        rep = self.engine().run()
        self.assertEqual(rep.pulled, ["agents/codex/skills/n/SKILL.md"])
        self.assertEqual((self.codex / "skills/n/SKILL.md").read_text(), "hi")

    def test_unknown_agent_or_denied_repo_key_is_ignored(self):
        write(self.repo / "agents/nobody/x.md", "x")
        write(self.repo / "agents/codex/auth.json", "x")
        write(self.repo / "agents/codex/../escape.md", "x")
        self.assertEqual(self.engine().run().pulled, [])

    def test_transform_push_hides_project_tables(self):
        (self.codex / "config.toml").write_bytes(TOML_A.encode())
        rep = self.engine().run()
        self.assertEqual(rep.pushed, ["agents/codex/config.toml"])
        pushed = (self.repo / "agents/codex/config.toml").read_text()
        self.assertIn("[tui]", pushed)
        self.assertNotIn("projects", pushed)

    def test_transform_pull_keeps_local_project_tables_and_is_stable(self):
        e = self.engine()
        (self.codex / "config.toml").write_bytes(TOML_A.encode())
        e.run(); e.save_state()
        # another device changed a non-project setting
        (self.repo / "agents/codex/config.toml").write_bytes(b'model = "gpt-6"\n\n[tui]\ntheme = "dark"\n')
        e2 = self.engine()
        rep = e2.run(); e2.save_state()
        self.assertEqual(rep.pulled, ["agents/codex/config.toml"])
        merged = (self.codex / "config.toml").read_text()
        self.assertIn('model = "gpt-6"', merged)
        self.assertIn("[projects.'c:\\a']", merged)
        rep = self.engine().run()
        self.assertEqual((rep.pushed, rep.pulled, rep.conflicts), ([], [], []))

    def test_unparseable_config_is_blocked_not_synced(self):
        (self.codex / "config.toml").write_bytes(b"[broken\nx = 1\n")
        rep = self.engine().run()
        self.assertEqual(rep.pushed, [])
        self.assertEqual(rep.blocked, [("agents/codex/config.toml", ["unparseable"])])

    def test_secret_in_transformed_file_is_blocked(self):
        (self.codex / "config.toml").write_bytes(b'api_key = "abcdefghijklmnopqrst"\n')
        rep = self.engine().run()
        self.assertEqual(rep.pushed, [])
        self.assertEqual(len(rep.blocked), 1)

    def test_claude_rules_unchanged_alongside_agents(self):
        write(self.home / "skills/a.md", "v1")
        rep = self.engine().run()
        self.assertEqual(rep.pushed, ["files/skills/a.md"])


if __name__ == "__main__":
    unittest.main()
```

`tests/test_multi_agent_sync.py`:
```python
import tempfile
import unittest
from pathlib import Path
from orca_sync.agents.spec import AgentSpec
from orca_sync.sync import sync_once
from tests.helpers import make_device, make_remote, write


class MultiAgentSyncTests(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.tmp = Path(self._t.name)
        self.addCleanup(self._t.cleanup)
        remote = make_remote(self.tmp)
        self.a = make_device(self.tmp, "a", remote)
        self.b = make_device(self.tmp, "b", remote)
        self.ca, self.cb = self.tmp / "a" / "codex", self.tmp / "b" / "codex"
        for paths, home in ((self.a, self.ca), (self.b, self.cb)):
            paths.agents = [AgentSpec("codex", str(home), allow=["skills/**", "AGENTS.md"])]

    def test_codex_files_travel_between_devices(self):
        write(self.ca / "AGENTS.md", "be kind")
        write(self.ca / "auth.json", "secret-do-not-sync")
        sync_once(self.a)
        sync_once(self.b)
        self.assertEqual((self.cb / "AGENTS.md").read_text(), "be kind")
        self.assertFalse((self.cb / "auth.json").exists())
        write(self.cb / "AGENTS.md", "be kinder")
        sync_once(self.b)
        sync_once(self.a)
        self.assertEqual((self.ca / "AGENTS.md").read_text(), "be kinder")

    def test_claude_sync_still_works_with_agents_enabled(self):
        write(self.a.claude_home / "skills/foo/SKILL.md", "v1")
        sync_once(self.a)
        sync_once(self.b)
        self.assertEqual((self.b.claude_home / "skills/foo/SKILL.md").read_text(), "v1")


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m unittest tests.test_engine_agents tests.test_multi_agent_sync -v`
Expected: failures/errors (`Engine` has no `agents`, `Paths` has no `agents`).

- [ ] **Step 3: Replace `orca_sync/engine.py`** with:

```python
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
```

- [ ] **Step 4: Modify `orca_sync/sync.py`**

Change the import line `from dataclasses import dataclass` to `from dataclasses import dataclass, field`. In `Paths`, add the field after `exchange_dir`:
```python
    agents: list = field(default_factory=list)
```
In `sync_once`, change the engine construction to:
```python
        engine = Engine(paths.claude_home, paths.repo, paths.state, paths.conflicts, mapper,
                        agents=paths.agents)
```

- [ ] **Step 5: Run the whole suite**

Run: `python -m unittest discover -s tests -v`
Expected: all PASS (78 earlier tests + new ones). In `test_unknown_agent_or_denied_repo_key_is_ignored`, if Windows normalises `agents/codex/../escape.md` when writing the fixture, delete that one `write(...)` line; the `..` case is already covered in `test_agent_spec.py`.

- [ ] **Step 6: Commit**

```bash
git add -A
git commit -m "feat: multi-agent config engine with transforms"
```

---

### Task 4: Adapter-driven session export/import (Claude behaviour preserved)

**Files:**
- Create: `orca_sync/sessions/adapters.py` (Claude part only in this task)
- Modify (full replacement): `orca_sync/sessions/export.py`, `orca_sync/sessions/importer.py`
- Modify: `tests/test_export.py`, `tests/test_importer.py` (layout path updates only)

**Interfaces:**
- Produces:
  - `SessionRef(path: Path, rel: str, project_id: str, sid: str, extra: Path | None = None)`; `Discovery(refs: list[SessionRef], unknown: list[str])`.
  - Adapter protocol (duck-typed): attributes `agent_id: str`, `recursive: bool`; methods `discover() -> Discovery`, `target(pid, rel) -> Path`, `sid_of(rel) -> str`, `fork_rel(rel, old_sid, new_sid) -> str`, `copy_extra(incoming: Path, dest: Path, old_sid: str, new_sid: str) -> None`.
  - `ClaudeSessions(claude_home, mapper)`.
  - `export_all(adapters, exchange, tmp_dir, device_id, manifest, device, max_age_days=60, quiet_secs=30, now=None, dry_run=False) -> ExportReport`; `import_all(adapters, exchange, tmp_dir, own_device_id, manifest, device, state_path, quiet_secs=30, now=None, dry_run=False) -> ImportReport`.
  - Backward-compatible wrappers with the **old signatures**: `export_sessions(claude_home, exchange, tmp_dir, device_id, mapper, manifest, device, **kw)` and `import_sessions(claude_home, exchange, tmp_dir, own_device_id, mapper, manifest, device, state_path, **kw)`, each running a single `ClaudeSessions`.
  - New exchange layout: `exchange/<device>/<agent>/<project-id>/<rel>`. Report keys become `"<agent>/<pid>/<rel>"` (export) and `"<device>/<agent>/<pid>/<rel>"` (import). `relation`, `ExportReport`, `ImportReport` are unchanged.

- [ ] **Step 1: Update the existing tests first (they must fail for the right reason)**

Apply these exact replacements:

`tests/test_export.py`
- In `out()`: `return self.exchange / "devA" / "app" / f"{sid}.jsonl"` → `return self.exchange / "devA" / "claude" / "app" / f"{sid}.jsonl"`
- In `test_exports_normalised`: `self.assertEqual(rep.exported, [f"app/{SID}.jsonl"])` → `self.assertEqual(rep.exported, [f"claude/app/{SID}.jsonl"])`
- In `test_session_folder_is_copied`: `self.exchange / "devA" / "app" / SID / "subagents" / "a.jsonl"` → `self.exchange / "devA" / "claude" / "app" / SID / "subagents" / "a.jsonl"`

`tests/test_importer.py`
- In `incoming()`: `f = self.exchange / dev / pid / f"{sid}.jsonl"` → `f = self.exchange / dev / "claude" / pid / f"{sid}.jsonl"`
- In `test_new_session_is_created_and_localised`: `[f"devA/app/{SID}.jsonl"]` → `[f"devA/claude/app/{SID}.jsonl"]`
- In `test_session_folder_is_copied`: `self.exchange / "devA" / "app" / SID / "x"` → `self.exchange / "devA" / "claude" / "app" / SID / "x"`

Run: `python -m unittest tests.test_export tests.test_importer`
Expected: FAIL (the code still writes the old layout).

- [ ] **Step 2: Create `orca_sync/sessions/adapters.py`**

```python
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
```

- [ ] **Step 3: Replace `orca_sync/sessions/export.py`** with:

```python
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
```

- [ ] **Step 4: Replace `orca_sync/sessions/importer.py`** with:

```python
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
```

- [ ] **Step 5: Run the whole suite**

Run: `python -m unittest discover -s tests -v`
Expected: all PASS, including every previously existing session test (`test_export`, `test_importer`, `test_sessions_sync`). `test_sessions_sync.py` needs no change because it goes through `sessions_sync`, which still calls the wrappers' names via `run.py` (updated in Task 5; until then it keeps using `export_sessions`/`import_sessions`, which exist).

- [ ] **Step 6: Commit**

```bash
git add -A
git commit -m "refactor: adapter-driven session export/import; Claude via ClaudeSessions"
```

---

### Task 5: Codex session adapter

**Files:**
- Modify: `orca_sync/sessions/adapters.py` (add `CodexSessions`), `orca_sync/sessions/run.py`, `orca_sync/sync.py` (`Paths`)
- Create: `tests/test_codex_sessions.py`

**Interfaces:**
- Consumes: `normalise_path`, `PLACEHOLDER` from `pathrewrite`; `Manifest`, `Device`.
- Produces: `CodexSessions(codex_home, manifest, device)` implementing the adapter protocol with `agent_id = "codex"`, `recursive = True`; `Paths.session_agents: tuple[str, ...] = ("claude",)`, `Paths.codex_home: Path | None = None`, property `Paths.codex -> Path` (`codex_home` or `~/.codex`); `run.build_adapters(paths, manifest, device, mapper) -> list`.

- [ ] **Step 1: Write the failing test** — `tests/test_codex_sessions.py`

```python
import json
import tempfile
import time
import unittest
from pathlib import Path
from orca_sync.pathmap import Device, Manifest, Project
from orca_sync.sessions.adapters import CodexSessions
from orca_sync.sessions.run import sessions_sync
from orca_sync.sync import Paths

SID = "01a148eb-e4e1-7000-8000-000000000001"
WIN = r"C:\Users\a\app"
POSIX = "/home/b/app"
REL = f"2026/10/17/rollout-2026-10-17T16-13-01-{SID}.jsonl"


def meta(cwd_json: str, sid=SID, n=0) -> bytes:
    return (f'{{"timestamp":"t","type":"session_meta","payload":{{"session_id":"{sid}",'
            f'"id":"{sid}","cwd":"{cwd_json}","n":{n}}}}}\n').encode()


def turn(cwd_json: str, n: int) -> bytes:
    return f'{{"type":"turn_context","payload":{{"cwd":"{cwd_json}","n":{n}}}}}\n'.encode()


WIN_CWD = "C:\\\\Users\\\\a\\\\app\\\\src"
POSIX_CWD = "/home/b/app/src"


class DiscoverTests(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.tmp = Path(self._t.name)
        self.addCleanup(self._t.cleanup)
        self.home = self.tmp / "codex"
        self.manifest = Manifest([Project("app"), Project("sub")])
        self.device = Device("x", {"app": WIN, "sub": WIN + r"\src"})

    def put(self, rel, data):
        p = self.home / "sessions" / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        return p

    def test_project_detected_from_first_line_longest_root_wins(self):
        self.put(REL, meta(WIN_CWD))
        found = CodexSessions(self.home, self.manifest, self.device).discover()
        self.assertEqual([(r.project_id, r.rel, r.sid) for r in found.refs], [("sub", REL, SID)])

    def test_unknown_cwd_and_odd_files_are_not_exported(self):
        self.put(REL, meta("D:\\\\elsewhere"))
        self.put("2026/10/17/notes.jsonl", meta(WIN_CWD))
        self.put("2026/10/17/rollout-no-uuid.jsonl", meta(WIN_CWD))
        found = CodexSessions(self.home, self.manifest, self.device).discover()
        self.assertEqual(found.refs, [])
        self.assertEqual(found.unknown, ["D:\\elsewhere"])

    def test_archived_sessions_are_ignored(self):
        p = self.home / "archived_sessions" / f"rollout-x-{SID}.jsonl"
        p.parent.mkdir(parents=True)
        p.write_bytes(meta(WIN_CWD))
        self.assertEqual(CodexSessions(self.home, self.manifest, self.device).discover().refs, [])

    def test_helpers(self):
        ad = CodexSessions(self.home, self.manifest, self.device)
        self.assertEqual(ad.sid_of(REL), SID)
        self.assertEqual(ad.fork_rel(REL, SID, "NEW"), REL.replace(SID, "NEW"))
        self.assertEqual(ad.target("app", REL), self.home / "sessions" / REL)


class TwoDeviceCodexTests(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.tmp = Path(self._t.name)
        self.addCleanup(self._t.cleanup)
        self.ex = self.tmp / "exchange"
        self.a = self.make("a", WIN)
        self.b = self.make("b", POSIX)
        self.fa = self.tmp / "a" / "codex" / "sessions" / REL
        self.fb = self.tmp / "b" / "codex" / "sessions" / REL
        self.fa.parent.mkdir(parents=True)
        self.later = time.time() + 3600

    def make(self, name, root):
        home, base = self.tmp / name / "claude", self.tmp / name / "orca-sync"
        (base / "repo").mkdir(parents=True)
        home.mkdir(parents=True)
        paths = Paths(home, base, self.ex, session_agents=("claude", "codex"),
                      codex_home=self.tmp / name / "codex")
        Manifest([Project("app")]).save(paths.manifest)
        Device("x", {"app": root}).save(paths.device)
        return paths

    def sync(self, paths, **kw):
        return sessions_sync(paths, now=self.later, **kw)

    def test_codex_session_travels_windows_to_posix_and_back(self):
        self.fa.write_bytes(meta(WIN_CWD) + turn(WIN_CWD, 1))
        self.sync(self.a)
        self.sync(self.b)
        self.assertEqual(self.fb.read_bytes(), meta(POSIX_CWD) + turn(POSIX_CWD, 1))
        self.fb.write_bytes(self.fb.read_bytes() + turn(POSIX_CWD, 2))
        self.sync(self.b)
        self.sync(self.a)
        self.assertEqual(self.fa.read_bytes(), meta(WIN_CWD) + turn(WIN_CWD, 1) + turn(WIN_CWD, 2))

    def test_divergence_forks_with_renamed_file_and_new_id(self):
        self.fa.write_bytes(meta(WIN_CWD))
        self.sync(self.a)
        self.sync(self.b)
        self.fa.write_bytes(meta(WIN_CWD) + turn(WIN_CWD, 2))
        self.fb.write_bytes(self.fb.read_bytes() + turn(POSIX_CWD, 9))
        self.sync(self.a)
        self.sync(self.b)
        self.assertEqual(self.fb.read_bytes(), meta(POSIX_CWD) + turn(POSIX_CWD, 9))
        forks = [p for p in self.fb.parent.glob("rollout-*.jsonl") if SID not in p.name]
        self.assertEqual(len(forks), 1)
        data = forks[0].read_bytes()
        self.assertNotIn(SID.encode(), data)
        self.assertIn(b'"n":2', data)

    def test_claude_only_paths_do_not_touch_codex(self):
        self.a.session_agents = ("claude",)
        self.fa.write_bytes(meta(WIN_CWD))
        self.sync(self.a)
        self.assertFalse((self.ex / self.deviceid(self.a) / "codex").exists())

    def deviceid(self, paths):
        return json.loads(paths.device.read_text(encoding="utf-8"))["device_id"]


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m unittest tests.test_codex_sessions -v`
Expected: ImportError (`CodexSessions`) / `TypeError` (`Paths` has no `session_agents`).

- [ ] **Step 3: Add `CodexSessions` to `orca_sync/sessions/adapters.py`**

Add these imports at the top of the file (merge with the existing ones):
```python
import json
import re

from .pathrewrite import PLACEHOLDER, normalise_path
```
Append at the end of the file:
```python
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
```

- [ ] **Step 4: Modify `orca_sync/sync.py` (`Paths`)**

Add fields after `agents`:
```python
    session_agents: tuple = ("claude",)
    codex_home: Path | None = None
```
In `__post_init__` add:
```python
        if self.codex_home is not None:
            self.codex_home = Path(self.codex_home)
```
Add a property next to the others:
```python
    @property
    def codex(self) -> Path: return self.codex_home or Path.home() / ".codex"
```

- [ ] **Step 5: Replace `orca_sync/sessions/run.py`** with:

```python
from ..pathmap import Device, Manifest, PathMapper
from .adapters import ClaudeSessions, CodexSessions
from .export import export_all
from .importer import import_all


def load_device(paths) -> Device:
    device = Device.load(paths.device)
    if device.ensure_id():
        device.save(paths.device)
    return device


def build_adapters(paths, manifest, device, mapper) -> list:
    adapters = []
    if "claude" in paths.session_agents:
        adapters.append(ClaudeSessions(paths.claude_home, mapper))
    if "codex" in paths.session_agents:
        adapters.append(CodexSessions(paths.codex, manifest, device))
    return adapters


def sessions_sync(paths, dry_run=False, now=None, quiet_secs=30):
    manifest = Manifest.load(paths.manifest)
    device = load_device(paths)
    mapper = PathMapper(manifest, device)
    adapters = build_adapters(paths, manifest, device, mapper)
    exp = export_all(adapters, paths.exchange, paths.tmp_dir, device.device_id, manifest,
                     device, max_age_days=device.max_age_days, quiet_secs=quiet_secs,
                     now=now, dry_run=dry_run)
    imp = import_all(adapters, paths.exchange, paths.tmp_dir, device.device_id, manifest,
                     device, paths.import_state, quiet_secs=quiet_secs, now=now,
                     dry_run=dry_run)
    return exp, imp
```

- [ ] **Step 6: Run the whole suite**

Run: `python -m unittest discover -s tests -v`
Expected: all PASS. In `test_unknown_cwd_and_odd_files_are_not_exported`, the expected `unknown` value `["D:\\elsewhere"]` is a Python literal for the single-backslash path `D:\elsewhere` that the JSON `"D:\\\\elsewhere"` decodes to.

- [ ] **Step 7: Commit**

```bash
git add -A
git commit -m "feat: Codex session adapter and adapter-based sessions_sync"
```

---

### Task 6: CLI, doctor, README, smoke test

**Files:**
- Modify (full replacement): `orca_sync/cli.py`
- Modify: `orca_sync/doctor.py`, `README.md`

**Interfaces:**
- Produces: global options `--codex-home DIR`, `--session-agents claude,codex` (default: `claude` plus `codex` when `<codex-home>/sessions` exists); `agents` command; `Paths` built with `agents=[specs whose home exists]`.

- [ ] **Step 1: Replace `orca_sync/cli.py`** with:

```python
import argparse
import subprocess
import sys
from pathlib import Path

from .agents.spec import load_specs
from .doctor import run_doctor
from .pathmap import Project
from .sessions.run import sessions_sync
from .sync import Paths, add_project, bootstrap, init_repo, sync_once
from .watch import run_watch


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
        print(f"  BLOCKED ({', '.join(why)}): {key}")


def build_paths(a) -> Paths:
    root = Path(a.root)
    codex_home = Path(a.codex_home) if a.codex_home else Path.home() / ".codex"
    specs = [s for s in load_specs(root / "agents.json") if s.home_path().is_dir()]
    if a.session_agents:
        session_agents = tuple(x.strip() for x in a.session_agents.split(",") if x.strip())
    else:
        session_agents = ("claude", "codex") if (codex_home / "sessions").is_dir() else ("claude",)
    return Paths(Path(a.claude_home), root, Path(a.exchange) if a.exchange else None,
                 agents=specs, session_agents=session_agents,
                 codex_home=codex_home if a.codex_home else None)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="orca_sync")
    ap.add_argument("--claude-home", default=str(Path.home() / ".claude"))
    ap.add_argument("--root", default=str(Path.home() / ".orca-sync"))
    ap.add_argument("--exchange", default=None)
    ap.add_argument("--codex-home", default=None)
    ap.add_argument("--session-agents", default=None,
                    help="comma list, e.g. claude,codex (default: auto-detect)")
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

    p = sub.add_parser("sessions-sync")
    p.add_argument("--dry-run", action="store_true")

    p = sub.add_parser("watch")
    p.add_argument("--interval", type=int, default=30)
    p.add_argument("--config-every", type=int, default=600)
    p.add_argument("--no-config", action="store_true")

    sub.add_parser("doctor")
    sub.add_parser("agents")

    a = ap.parse_args(argv)
    try:
        paths = build_paths(a)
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
        elif a.cmd == "sessions-sync":
            exp, imp = sessions_sync(paths, dry_run=a.dry_run)
            tag = "[dry-run] " if a.dry_run else ""
            print(f"{tag}exported {len(exp.exported)}, created {len(imp.created)}, "
                  f"extended {len(imp.extended)}, forked {len(imp.forked)}, "
                  f"live-skipped {len(exp.skipped_live) + len(imp.skipped_live)}")
            for name in sorted(set(exp.skipped_unknown) | set(imp.skipped_unknown)):
                print(f"  skipped unregistered project: {name}")
        elif a.cmd == "watch":
            print("watching (Ctrl+C to stop)")
            try:
                run_watch(paths, interval=a.interval, config_every=a.config_every,
                          with_config=not a.no_config)
            except KeyboardInterrupt:
                print("stopped")
        elif a.cmd == "agents":
            print("claude: built in (skills, agents, commands, CLAUDE.md, keybindings, memory)")
            for spec in load_specs(paths.root / "agents.json"):
                home = spec.home_path()
                n = sum(1 for _ in spec.iter_rel_files())
                state = f"{n} syncable file(s)" if home.is_dir() else "not installed"
                print(f"{spec.id}: {home} -> {state}")
            print("session sync enabled for: " + ", ".join(paths.session_agents))
        elif a.cmd == "doctor":
            ok = True
            for good, msg in run_doctor(paths):
                print(("[ok]   " if good else "[todo] ") + msg)
                ok = ok and good
            return 0 if ok else 1
    except (RuntimeError, subprocess.CalledProcessError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0
```

- [ ] **Step 2: Modify `orca_sync/doctor.py`** — add inside `run_doctor`, before `return checks`:

```python
    for spec in paths.agents:
        checks.append((True, f"agent '{spec.id}' detected at {spec.home_path()}"))
    checks.append((True, "session sync enabled for: " + ", ".join(paths.session_agents)))
```

- [ ] **Step 3: Update `README.md`** — add before "## Cross-OS notes":

````markdown
## Other AI agents
`python -m orca_sync agents` lists the agents it knows and what it would sync. Built in: **Claude**
(everything described above), **Codex** (`~/.codex`: skills, AGENTS.md, prompts, config.toml with the
machine-specific `[projects.*]` tables kept local) and **OpenCode** (`~/.config/opencode`: settings and
plugins). Credentials, SQLite databases, logs, caches and sandbox folders are never synced, for any agent.

Add another agent in `~/.orca-sync/agents.json`:
```json
{"agents": {"myagent": {"home": "~/.myagent", "allow": ["AGENTS.md", "skills/**"], "deny": []}}}
```
**Codex sessions** sync like Claude's (same Syncthing exchange folder; `sessions-sync` and `watch` pick
Codex up automatically when `~/.codex/sessions` exists). The project of a Codex session is taken from the
working directory recorded in the file, so register the project (`add-project`) on every device first.
Imported Codex sessions are plain files; whether Codex lists them without rescanning has to be checked on a
real second device. OpenCode sessions are **not** synced (they live in a SQLite database that also holds
credentials); see `docs/superpowers/notes/opencode-sessions.md`.
````

- [ ] **Step 4: Run the whole suite**

Run: `python -m unittest discover -s tests -v`
Expected: all PASS.

- [ ] **Step 5: Smoke test with throwaway folders (no real data touched)**

```bash
cd /c/Users/COMPUTER/orca/projects/orca-sync
S=$(mktemp -d)
mkdir -p "$S/h" "$S/root/repo" "$S/ex" "$S/codex/skills/demo"
echo "# demo" > "$S/codex/skills/demo/SKILL.md"
echo '{"projects":[]}' > "$S/root/repo/projects.json"
echo '{"base_dir":"'"$S"'/p","overrides":{}}' > "$S/root/device.json"
A="--claude-home $S/h --root $S/root --exchange $S/ex --codex-home $S/codex"
python -m orca_sync $A agents
python -m orca_sync $A doctor
python -m orca_sync $A sessions-sync --dry-run
```
Expected: `agents` shows `codex: <path> -> 1 syncable file(s)` and `opencode: ... -> not installed` or its real count, and `session sync enabled for: claude, codex`; `doctor` shows the Syncthing marker as `[todo]` and exits 1; `sessions-sync --dry-run` prints all zeros.

- [ ] **Step 6: Read-only dry run against the real home folders, then stop for user review**

```bash
python -m orca_sync --root "$S/root" --exchange "$S/ex" agents
python -m orca_sync --root "$S/root" --exchange "$S/ex" sync --dry-run
```
Expected: `agents` lists real Codex/OpenCode file counts; the config dry run is made against the throwaway repo clone only if `$S/root/repo` is a git clone. If it is not (it is just a folder), skip the second command and instead report the `agents` counts. Review what would sync before any real run.

- [ ] **Step 7: Commit**

```bash
git add -A
git commit -m "feat: agents command, Codex auto-detect, docs"
```

---

### Task 7: OpenCode session investigation (answer a question, ship notes only)

**Files:**
- Create: `docs/superpowers/notes/opencode-sessions.md`

**Interfaces:**
- Produces: a notes file recording facts and a go/no-go recommendation for an OpenCode session adapter. No source code changes. Nothing exported by this task is committed.

Rules: never open `opencode.db` directly for writing; never print conversation content (record key names and JSON paths only); never leave exported session files behind; do all import experiments in an isolated data directory.

- [ ] **Step 1: Read the CLI contract**

Run: `opencode session export --help`, `opencode session import --help`, `opencode session list --help`.
Record the exact flags (output to stdout or a file? argument is a session id? accepts a URL or file for import?).

- [ ] **Step 2: Export one real session to a temp file and describe only its structure**

```bash
T=$(mktemp -d)
opencode session list            # note one session id (ids only, ignore titles)
opencode session export <id-from-list> > "$T/s.json"     # adjust to the flags found in step 1
python - "$T/s.json" <<'PYEOF'
import json, sys
d = json.load(open(sys.argv[1], encoding="utf-8"))
def walk(o, path="$", depth=0):
    if depth > 3: return
    if isinstance(o, dict):
        for k, v in o.items():
            print(f"{path}.{k}: {type(v).__name__}")
            walk(v, f"{path}.{k}", depth + 1)
    elif isinstance(o, list) and o:
        print(f"{path}[]: list of {len(o)} {type(o[0]).__name__}")
        walk(o[0], f"{path}[0]", depth + 1)
walk(d)
PYEOF
```
Record: top-level keys, where the project/working directory is stored (search string values for a known project path and print only the JSON path), whether the session id appears in the document and in message ids, and the file size.

- [ ] **Step 3: Test `session import` in an isolated data directory**

Check whether OpenCode honours `XDG_DATA_HOME` on this machine: run `XDG_DATA_HOME="$T/data" XDG_CONFIG_HOME="$T/cfg" XDG_STATE_HOME="$T/state" opencode session list` and confirm that `$T/data/opencode/opencode.db` appears and the real database is untouched (compare its modified time before and after). If the variable is not honoured, **stop this step** and record that isolation was not possible (do not import into the real database).
If isolated: import `$T/s.json` once, run `session list`, import it a second time, run `session list` again, and record whether the second import replaced, duplicated, errored, and whether the session id was preserved. Also edit one path string in a copy of the JSON (use the working-directory path found in step 2) and import that copy, to see whether a translated working directory is accepted.

- [ ] **Step 4: Check export while the background service runs**

Run `opencode service --help`; if the service is running (`opencode api` or the service status shows it), re-run the export from step 2 and note whether it still works.

- [ ] **Step 5: Write `docs/superpowers/notes/opencode-sessions.md`**

Sections: **CLI contract** (flags found), **JSON shape** (key names only), **Working directory field** (JSON path), **Import behaviour** (idempotent? id-preserving? path-translation OK?), **Service interaction**, **Recommendation**: `GO` (import is non-destructive and id-preserving or id-rewritable, working directory is a rewritable field) or `NO-GO` (with the blocking reason), and if GO, a one-paragraph sketch of an `OpenCodeSessions` adapter (unit = whole JSON document, replace-or-fork).

- [ ] **Step 6: Clean up and commit**

```bash
rm -rf "$T"
git add docs/superpowers/notes/opencode-sessions.md
git commit -m "docs: OpenCode session sync investigation"
```
Confirm `git status` shows no exported session files.

---

## Self-Review (spec coverage)

- Registry (`AgentSpec`, built-ins, user `agents.json`, global deny that cannot be overridden): Task 1.
- `projects-table` transform with stability guarantee: Task 2.
- Repo layout `agents/<id>/...` with Claude keys unchanged; engine uses transforms; unparseable files reported: Task 3.
- Adapter interface and generic exporter/importer, Claude behaviour preserved, new exchange layout: Task 4 (existing tests updated only for layout).
- Codex adapter: project from first-line `cwd`, longest root wins, rename on fork, date path preserved, archived ignored, unknown reported: Task 5.
- CLI `agents`, auto-detect, doctor, README incl. the Codex visibility caveat: Task 6.
- OpenCode investigation with go/no-go and no database writes: Task 7.
- Spec "open question 1" (does Codex list imported rollouts without touching its SQLite) cannot be answered by unit tests; it needs a real second device after the first real sync and is called out in the README and in the final report.
- Out of scope respected: no SQLite writes, no Antigravity, no OpenCode adapter code.
- Type consistency: `AgentSpec` methods used by the engine (`home_path`, `matches`, `transform_for`, `iter_rel_files`) match Task 1; adapter methods used by `import_all` (`agent_id`, `recursive`, `target`, `sid_of`, `fork_rel`, `copy_extra`) match both adapters; `Paths` fields added in Tasks 3 and 5 (`agents`, `session_agents`, `codex_home`, `codex`) are the ones `build_paths` and `build_adapters` use.
