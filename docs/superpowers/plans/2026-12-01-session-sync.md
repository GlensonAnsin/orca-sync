# orca-sync: Session Sync (Layers 3 + 4) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Sessions created or continued on one device appear on the user's other devices (Windows/macOS/Linux) within about a minute, with project paths translated, using an exchange folder that Syncthing shares.

**Architecture:** Each device exports translated copies of its recent session files into its own `exchange/<device-id>/<project-id>/` folder (single writer per folder, so Syncthing never sees conflicts) and imports from the other devices' folders into the local `~/.claude/projects/<encoded>/` folders. Only the `cwd` JSON field is rewritten (`{{PROJECT_ROOT}}` placeholder); all other bytes are copied unchanged. Import overwrites a local session only when the incoming file strictly extends it; otherwise it forks the incoming one under a new session id.

**Tech Stack:** Python 3.12 stdlib only, `unittest`. Syncthing (installed by the user, not by this tool).

**Spec:** `docs/superpowers/specs/2026-12-01-session-sync-design.md`. Builds on `orca_sync/pathmap.py` (`Manifest`, `Device`, `PathMapper`, `encode_path`), `orca_sync/sync.py` (`Paths`, `sync_once`) and `orca_sync/cli.py` from the first plan.

## Global Constraints

- Stdlib only; Python 3.12; must work on Windows, macOS and Linux (CI matrix already exists).
- Session bytes other than `cwd` values are never modified (regex replace on the raw line; no JSON re-serialisation of whole lines).
- Never delete or truncate a local session file; import overwrites only when the incoming file strictly extends the local one.
- Skip any file modified in the last 30 seconds (`quiet_secs=30`), on both export and import.
- Default `max_age_days = 60`; configurable in `device.json`.
- Only `projects/<enc>/<sid>.jsonl` and the `<sid>/` folder are touched; nothing else in `~/.claude`.
- Every operation supports `--dry-run`.
- Run tests with: `python -m unittest discover -s tests -v`

---

## File Structure

```
orca_sync/
  pathmap.py            # MODIFY: Device gains device_id, max_age_days, ensure_id()
  sync.py               # MODIFY: Paths gains exchange_dir override + exchange/tmp_dir/import_state props
  cli.py                # MODIFY: sessions-sync, watch, doctor, --exchange
  sessions/
    __init__.py         # empty
    common.py           # iter_lines, write_atomic, read_json, write_json
    pathrewrite.py      # normalise_line, localise_line
    fork.py             # fork_line
    export.py           # export_sessions, ExportReport
    importer.py         # import_sessions, ImportReport, relation
    run.py              # load_device, sessions_sync
  watch.py              # run_watch
  doctor.py             # run_doctor
tests/
  test_pathrewrite.py
  test_fork_and_device.py
  test_export.py
  test_importer.py
  test_sessions_sync.py   # two-device integration + watch
README.md               # MODIFY: Syncthing setup
```

---

### Task 1: Path rewriting

**Files:**
- Create: `orca_sync/sessions/__init__.py` (empty), `orca_sync/sessions/pathrewrite.py`, `tests/test_pathrewrite.py`

**Interfaces:**
- Produces: `PLACEHOLDER = "{{PROJECT_ROOT}}"`; `normalise_line(line: bytes, project_root: str) -> bytes`; `localise_line(line: bytes, project_root: str) -> bytes`. Lines without a rewritable `cwd` are returned as the identical object.

- [ ] **Step 1: Write the failing test** — `tests/test_pathrewrite.py`

```python
import unittest
from orca_sync.sessions.pathrewrite import PLACEHOLDER, localise_line, normalise_line

WIN_ROOT = r"C:\Users\a\app"
POSIX_ROOT = "/home/b/app"
WIN_LINE = rb'{"type":"user","cwd":"C:\\Users\\a\\app\\src","note":"C:\\Users\\a\\app\\src"}' + b"\n"


class PathRewriteTests(unittest.TestCase):
    def test_normalise_windows_only_touches_cwd(self):
        out = normalise_line(WIN_LINE, WIN_ROOT)
        self.assertEqual(
            out,
            rb'{"type":"user","cwd":"{{PROJECT_ROOT}}/src","note":"C:\\Users\\a\\app\\src"}' + b"\n")

    def test_root_itself(self):
        line = rb'{"cwd":"C:\\Users\\a\\app"}' + b"\n"
        self.assertEqual(normalise_line(line, WIN_ROOT), b'{"cwd":"' + PLACEHOLDER.encode() + b'"}\n')

    def test_localise_to_posix(self):
        norm = normalise_line(WIN_LINE, WIN_ROOT)
        self.assertIn(b'"cwd":"/home/b/app/src"', localise_line(norm, POSIX_ROOT))

    def test_roundtrip_windows_is_byte_identical(self):
        self.assertEqual(localise_line(normalise_line(WIN_LINE, WIN_ROOT), WIN_ROOT), WIN_LINE)

    def test_posix_to_windows(self):
        line = b'{"cwd":"/home/b/app/x/y"}\n'
        norm = normalise_line(line, POSIX_ROOT)
        self.assertEqual(norm, b'{"cwd":"{{PROJECT_ROOT}}/x/y"}\n')
        self.assertEqual(localise_line(norm, WIN_ROOT), rb'{"cwd":"C:\\Users\\a\\app\\x\\y"}' + b"\n")

    def test_windows_match_is_case_insensitive(self):
        line = rb'{"cwd":"c:\\users\\A\\APP\\z"}' + b"\n"
        self.assertEqual(normalise_line(line, WIN_ROOT), b'{"cwd":"{{PROJECT_ROOT}}/z"}\n')

    def test_cwd_outside_root_is_untouched(self):
        line = rb'{"cwd":"D:\\other\\place"}' + b"\n"
        self.assertIs(normalise_line(line, WIN_ROOT), line)

    def test_sibling_with_common_prefix_is_untouched(self):
        line = rb'{"cwd":"C:\\Users\\a\\app2"}' + b"\n"
        self.assertIs(normalise_line(line, WIN_ROOT), line)

    def test_line_without_cwd_is_same_object(self):
        line = b'{"type":"assistant"}\n'
        self.assertIs(normalise_line(line, WIN_ROOT), line)
        self.assertIs(localise_line(line, WIN_ROOT), line)

    def test_escaped_cwd_inside_message_text_is_untouched(self):
        line = rb'{"text":"he said \"cwd\": \"C:\\Users\\a\\app\""}' + b"\n"
        self.assertIs(normalise_line(line, WIN_ROOT), line)

    def test_non_ascii_path(self):
        root = "C:\\Users\\a\\café"
        line = '{"cwd":"C:\\\\Users\\\\a\\\\café\\\\x"}\n'.encode("utf-8")
        norm = normalise_line(line, root)
        self.assertEqual(norm, '{"cwd":"{{PROJECT_ROOT}}/x"}\n'.encode("utf-8"))
        self.assertEqual(localise_line(norm, root), line)


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m unittest tests.test_pathrewrite -v`
Expected: ImportError (`orca_sync.sessions`).

- [ ] **Step 3: Write the implementation**

`orca_sync/sessions/__init__.py`: empty file.

`orca_sync/sessions/pathrewrite.py`:
```python
"""Translate the `cwd` field of a session line between a device's real project path
and a device-neutral placeholder. Every other byte of the line is left untouched."""
import json
import re

PLACEHOLDER = "{{PROJECT_ROOT}}"
_CWD_RE = re.compile(r'("cwd"\s*:\s*)"((?:[^"\\]|\\.)*)"')
_WIN_ROOT = re.compile(r"^[A-Za-z]:|^\\\\")


def _is_windows(root: str) -> bool:
    return bool(_WIN_ROOT.match(root))


def normalise_path(path: str, root: str) -> str:
    p = path.replace("\\", "/")
    r = root.replace("\\", "/").rstrip("/")
    if not r:
        return path
    a, b = (p.lower(), r.lower()) if _is_windows(root) else (p, r)
    if a == b:
        return PLACEHOLDER
    if a.startswith(b + "/"):
        return PLACEHOLDER + p[len(r):]
    return path


def localise_path(path: str, root: str) -> str:
    if not path.startswith(PLACEHOLDER):
        return path
    rest = path[len(PLACEHOLDER):]
    if _is_windows(root):
        return root.rstrip("\\/") + rest.replace("/", "\\")
    return root.rstrip("/") + rest


def _rewrite(line: bytes, fn) -> bytes:
    if b'"cwd"' not in line:
        return line
    text = line.decode("utf-8", errors="surrogateescape")

    def sub(m):
        try:
            value = json.loads('"' + m.group(2) + '"')
        except ValueError:
            return m.group(0)
        new = fn(value)
        if new == value:
            return m.group(0)
        return m.group(1) + json.dumps(new, ensure_ascii=False)

    out = _CWD_RE.sub(sub, text)
    return line if out == text else out.encode("utf-8", errors="surrogateescape")


def normalise_line(line: bytes, project_root: str) -> bytes:
    return _rewrite(line, lambda v: normalise_path(v, project_root))


def localise_line(line: bytes, project_root: str) -> bytes:
    return _rewrite(line, lambda v: localise_path(v, project_root))
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m unittest tests.test_pathrewrite -v`
Expected: PASS (11 tests).

- [ ] **Step 5: Commit**

```bash
git add -A
git commit -m "feat: session cwd path rewriting"
```

---

### Task 2: Fork helper, Device and Paths extensions, shared helpers

**Files:**
- Create: `orca_sync/sessions/fork.py`, `orca_sync/sessions/common.py`, `tests/test_fork_and_device.py`
- Modify: `orca_sync/pathmap.py` (class `Device`), `orca_sync/sync.py` (class `Paths`)

**Interfaces:**
- Produces:
  - `fork.fork_line(line: bytes, old_sid: str, new_sid: str) -> bytes`
  - `common.iter_lines(path) -> Iterator[bytes]`; `common.write_atomic(tmp_dir, dest, chunks: Iterable[bytes]) -> None`; `common.read_json(path) -> dict` (missing/invalid → `{}`); `common.write_json(path, data) -> None`
  - `Device(base_dir, overrides={}, device_id="", max_age_days=60)`; `Device.ensure_id() -> bool` (True if it generated one); `load`/`save` persist the new fields and still load old files.
  - `Paths(claude_home, root, exchange_dir=None)` with new properties `exchange` (= `exchange_dir` or `root/"exchange"`), `tmp_dir` (= `root/"tmp"`), `import_state` (= `root/"import_state.json"`).

- [ ] **Step 1: Write the failing test** — `tests/test_fork_and_device.py`

```python
import tempfile
import unittest
from pathlib import Path
from orca_sync.pathmap import Device
from orca_sync.sessions.common import iter_lines, read_json, write_atomic, write_json
from orca_sync.sessions.fork import fork_line
from orca_sync.sync import Paths


class ForkTests(unittest.TestCase):
    def test_replaces_every_occurrence(self):
        line = b'{"sessionId":"OLD","session_id":"OLD","x":"keep"}\n'
        self.assertEqual(fork_line(line, "OLD", "NEW"),
                         b'{"sessionId":"NEW","session_id":"NEW","x":"keep"}\n')

    def test_unrelated_line_unchanged(self):
        line = b'{"a":1}\n'
        self.assertEqual(fork_line(line, "OLD", "NEW"), line)


class DeviceTests(unittest.TestCase):
    def test_new_fields_roundtrip_and_ensure_id(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "device.json"
            dev = Device("base")
            self.assertTrue(dev.ensure_id())
            self.assertFalse(dev.ensure_id())
            dev.max_age_days = 30
            dev.save(p)
            dev2 = Device.load(p)
            self.assertEqual((dev2.device_id, dev2.max_age_days), (dev.device_id, 30))
            self.assertEqual(len(dev2.device_id), 12)

    def test_old_file_without_new_fields_still_loads(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "device.json"
            p.write_text('{"base_dir": "b", "overrides": {}}', encoding="utf-8")
            dev = Device.load(p)
            self.assertEqual((dev.device_id, dev.max_age_days), ("", 60))


class PathsTests(unittest.TestCase):
    def test_exchange_default_and_override(self):
        p = Paths(Path("h"), Path("r"))
        self.assertEqual(p.exchange, Path("r") / "exchange")
        self.assertEqual(p.tmp_dir, Path("r") / "tmp")
        self.assertEqual(p.import_state, Path("r") / "import_state.json")
        self.assertEqual(Paths(Path("h"), Path("r"), Path("x")).exchange, Path("x"))


class CommonTests(unittest.TestCase):
    def test_write_atomic_and_iter_lines(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            write_atomic(d / "tmp", d / "out" / "f.jsonl", [b"a\n", b"b\n"])
            self.assertEqual(list(iter_lines(d / "out" / "f.jsonl")), [b"a\n", b"b\n"])
            self.assertEqual(list((d / "tmp").iterdir()), [])

    def test_json_helpers(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "x.json"
            self.assertEqual(read_json(p), {})
            p.write_text("not json", encoding="utf-8")
            self.assertEqual(read_json(p), {})
            write_json(p, {"a": 1})
            self.assertEqual(read_json(p), {"a": 1})


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m unittest tests.test_fork_and_device -v`
Expected: ImportError.

- [ ] **Step 3: Write the implementation**

`orca_sync/sessions/fork.py`:
```python
def fork_line(line: bytes, old_sid: str, new_sid: str) -> bytes:
    """Re-label a session line. Session ids are UUIDs, so a plain byte replace is safe."""
    return line.replace(old_sid.encode(), new_sid.encode())
```

`orca_sync/sessions/common.py`:
```python
import json
import os
import shutil
import uuid
from pathlib import Path


def iter_lines(path):
    with open(path, "rb") as f:
        yield from f


def write_atomic(tmp_dir, dest, chunks) -> None:
    """Write to a temp file, then move into place so readers never see a partial file."""
    tmp_dir, dest = Path(tmp_dir), Path(dest)
    tmp_dir.mkdir(parents=True, exist_ok=True)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = tmp_dir / (uuid.uuid4().hex + ".tmp")
    with open(tmp, "wb") as f:
        for chunk in chunks:
            f.write(chunk)
    try:
        os.replace(tmp, dest)
    except OSError:  # different filesystem
        shutil.move(str(tmp), str(dest))


def read_json(path) -> dict:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def write_json(path, data) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(data, indent=1), encoding="utf-8")
```

`orca_sync/pathmap.py` — replace the `Device` dataclass with:
```python
@dataclass
class Device:
    base_dir: str
    overrides: dict = field(default_factory=dict)
    device_id: str = ""
    max_age_days: int = 60

    @classmethod
    def load(cls, path: Path) -> "Device":
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls(data["base_dir"], data.get("overrides", {}),
                   data.get("device_id", ""), data.get("max_age_days", 60))

    def save(self, path: Path) -> None:
        Path(path).write_text(
            json.dumps({"base_dir": self.base_dir, "overrides": self.overrides,
                        "device_id": self.device_id, "max_age_days": self.max_age_days},
                       indent=2) + "\n",
            encoding="utf-8")

    def ensure_id(self) -> bool:
        if self.device_id:
            return False
        self.device_id = uuid.uuid4().hex[:12]
        return True

    def local_path(self, project: Project) -> str:
        return self.overrides.get(project.id) or os.path.join(self.base_dir, project.id)
```
and add `import uuid` to the imports of `pathmap.py`.

`orca_sync/sync.py` — replace the `Paths` dataclass with:
```python
@dataclass
class Paths:
    claude_home: Path
    root: Path
    exchange_dir: Path | None = None

    def __post_init__(self):
        self.claude_home = Path(self.claude_home)
        self.root = Path(self.root)
        if self.exchange_dir is not None:
            self.exchange_dir = Path(self.exchange_dir)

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
    @property
    def exchange(self) -> Path: return self.exchange_dir or self.root / "exchange"
    @property
    def tmp_dir(self) -> Path: return self.root / "tmp"
    @property
    def import_state(self) -> Path: return self.root / "import_state.json"
```

- [ ] **Step 4: Run the whole suite**

Run: `python -m unittest discover -s tests -v`
Expected: PASS (earlier tests still green; the old `Device(...)` constructions in `test_pathmap.py` use positional `base_dir, overrides` and are unaffected).

- [ ] **Step 5: Commit**

```bash
git add -A
git commit -m "feat: session fork helper, device id/max-age, exchange paths"
```

---

### Task 3: Export (local → exchange)

**Files:**
- Create: `orca_sync/sessions/export.py`, `tests/test_export.py`

**Interfaces:**
- Consumes: `normalise_line`, `iter_lines`, `write_atomic`, `read_json`, `write_json`, `Manifest`, `Device`, `PathMapper`.
- Produces: `ExportReport(exported: list[str], skipped_live: list[str], skipped_unknown: list[str], skipped_old: int)`; `export_sessions(claude_home, exchange, tmp_dir, device_id, mapper, manifest, device, max_age_days=60, quiet_secs=30, now=None, dry_run=False) -> ExportReport`. Exported keys look like `"<project-id>/<sid>.jsonl"`. Output lives at `exchange/<device_id>/<project-id>/<sid>.jsonl`; signature manifest at `exchange/<device_id>/.manifest.json`.

- [ ] **Step 1: Write the failing test** — `tests/test_export.py`

```python
import os
import tempfile
import time
import unittest
from pathlib import Path
from orca_sync.pathmap import Device, Manifest, PathMapper, Project, encode_path
from orca_sync.sessions.export import export_sessions

ROOT = r"C:\Users\a\app"
SID = "11111111-1111-1111-1111-111111111111"
LINE = rb'{"sessionId":"11111111-1111-1111-1111-111111111111","cwd":"C:\\Users\\a\\app\\src"}' + b"\n"


class ExportTests(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.tmp = Path(self._t.name)
        self.addCleanup(self._t.cleanup)
        self.home = self.tmp / "claude"
        self.exchange = self.tmp / "exchange"
        self.manifest = Manifest([Project("app")])
        self.device = Device("x", {"app": ROOT}, device_id="devA")
        self.mapper = PathMapper(self.manifest, self.device)
        self.pdir = self.home / "projects" / encode_path(ROOT)
        self.pdir.mkdir(parents=True)

    def session(self, sid=SID, data=LINE):
        f = self.pdir / f"{sid}.jsonl"
        f.write_bytes(data)
        return f

    def run_export(self, **kw):
        kw.setdefault("now", time.time() + 3600)
        return export_sessions(self.home, self.exchange, self.tmp / "tmp", "devA",
                               self.mapper, self.manifest, self.device, **kw)

    def out(self, sid=SID):
        return self.exchange / "devA" / "app" / f"{sid}.jsonl"

    def test_exports_normalised(self):
        self.session()
        rep = self.run_export()
        self.assertEqual(rep.exported, [f"app/{SID}.jsonl"])
        self.assertEqual(
            self.out().read_bytes(),
            b'{"sessionId":"11111111-1111-1111-1111-111111111111","cwd":"{{PROJECT_ROOT}}/src"}\n')

    def test_unchanged_is_not_exported_again(self):
        self.session()
        self.run_export()
        self.assertEqual(self.run_export().exported, [])

    def test_changed_file_is_exported_again(self):
        f = self.session()
        self.run_export()
        f.write_bytes(LINE + LINE)
        self.assertEqual(len(self.run_export().exported), 1)

    def test_live_file_is_skipped(self):
        self.session()
        rep = self.run_export(now=time.time())
        self.assertEqual((rep.exported, len(rep.skipped_live)), ([], 1))
        self.assertFalse(self.out().exists())

    def test_old_file_is_skipped(self):
        f = self.session()
        old = time.time() - 90 * 86400
        os.utime(f, (old, old))
        rep = self.run_export(now=time.time())
        self.assertEqual((rep.exported, rep.skipped_old), ([], 1))

    def test_unknown_project_is_reported(self):
        other = self.home / "projects" / "some-other-folder"
        other.mkdir()
        (other / f"{SID}.jsonl").write_bytes(LINE)
        self.session()
        rep = self.run_export()
        self.assertEqual(rep.skipped_unknown, ["some-other-folder"])

    def test_session_folder_is_copied(self):
        self.session()
        sub = self.pdir / SID / "subagents"
        sub.mkdir(parents=True)
        (sub / "a.jsonl").write_bytes(b"x\n")
        self.run_export()
        self.assertEqual((self.exchange / "devA" / "app" / SID / "subagents" / "a.jsonl").read_bytes(), b"x\n")

    def test_dry_run_writes_nothing(self):
        self.session()
        rep = self.run_export(dry_run=True)
        self.assertEqual(len(rep.exported), 1)
        self.assertFalse(self.exchange.exists())

    def test_no_projects_dir(self):
        import shutil
        shutil.rmtree(self.home / "projects")
        self.assertEqual(self.run_export().exported, [])


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m unittest tests.test_export -v`
Expected: ImportError.

- [ ] **Step 3: Write the implementation** — `orca_sync/sessions/export.py`

```python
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
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m unittest tests.test_export -v`
Expected: PASS (9 tests).

- [ ] **Step 5: Commit**

```bash
git add -A
git commit -m "feat: export sessions to the exchange folder"
```

---

### Task 4: Import (exchange → local) with extend / fork logic

**Files:**
- Create: `orca_sync/sessions/importer.py`, `tests/test_importer.py`

**Interfaces:**
- Consumes: `localise_line`, `normalise_line`, `fork_line`, `iter_lines`, `write_atomic`, `read_json`, `write_json`.
- Produces:
  - `relation(local_lines: Iterable[bytes], incoming_lines: Iterable[bytes]) -> str` returning `"equal" | "extends" | "behind" | "diverged"` (`extends` = incoming has everything local has plus more).
  - `ImportReport(created, extended, forked, skipped_live, skipped_unknown: list[str])`.
  - `import_sessions(claude_home, exchange, tmp_dir, own_device_id, mapper, manifest, device, state_path, quiet_secs=30, now=None, dry_run=False) -> ImportReport`. Keys in the report are `"<device>/<project-id>/<sid>.jsonl"`. State file `{"seen": {key: [size, mtime_ns]}, "forks": {key: fork_sid}}`.

- [ ] **Step 1: Write the failing test** — `tests/test_importer.py`

```python
import os
import tempfile
import time
import unittest
from pathlib import Path
from orca_sync.pathmap import Device, Manifest, PathMapper, Project, encode_path
from orca_sync.sessions.common import read_json
from orca_sync.sessions.importer import import_sessions, relation

ROOT_B = "/home/b/app"
SID = "11111111-1111-1111-1111-111111111111"


def line(n, sid=SID):
    return f'{{"sessionId":"{sid}","cwd":"{{{{PROJECT_ROOT}}}}/src","n":{n}}}\n'.encode()


def local_line(n, sid=SID):
    return f'{{"sessionId":"{sid}","cwd":"/home/b/app/src","n":{n}}}\n'.encode()


class RelationTests(unittest.TestCase):
    def test_relations(self):
        a, b, c = b"a\n", b"b\n", b"c\n"
        self.assertEqual(relation([a, b], [a, b]), "equal")
        self.assertEqual(relation([a], [a, b]), "extends")
        self.assertEqual(relation([a, b], [a]), "behind")
        self.assertEqual(relation([a, b], [a, c]), "diverged")
        self.assertEqual(relation([], []), "equal")


class ImportTests(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.tmp = Path(self._t.name)
        self.addCleanup(self._t.cleanup)
        self.home = self.tmp / "claude"
        self.exchange = self.tmp / "exchange"
        self.manifest = Manifest([Project("app")])
        self.device = Device("x", {"app": ROOT_B}, device_id="devB")
        self.mapper = PathMapper(self.manifest, self.device)
        self.pdir = self.home / "projects" / encode_path(ROOT_B)
        self.state = self.tmp / "import_state.json"

    def incoming(self, data, sid=SID, dev="devA", pid="app"):
        f = self.exchange / dev / pid / f"{sid}.jsonl"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(data)
        return f

    def local(self, data, sid=SID):
        self.pdir.mkdir(parents=True, exist_ok=True)
        f = self.pdir / f"{sid}.jsonl"
        f.write_bytes(data)
        return f

    def run_import(self, **kw):
        kw.setdefault("now", time.time() + 3600)
        return import_sessions(self.home, self.exchange, self.tmp / "tmp", "devB",
                               self.mapper, self.manifest, self.device, self.state, **kw)

    def test_new_session_is_created_and_localised(self):
        self.incoming(line(1))
        rep = self.run_import()
        self.assertEqual(rep.created, [f"devA/app/{SID}.jsonl"])
        self.assertEqual((self.pdir / f"{SID}.jsonl").read_bytes(), local_line(1))

    def test_extending_incoming_replaces_local(self):
        self.local(local_line(1))
        self.incoming(line(1) + line(2))
        rep = self.run_import()
        self.assertEqual(len(rep.extended), 1)
        self.assertEqual((self.pdir / f"{SID}.jsonl").read_bytes(), local_line(1) + local_line(2))

    def test_local_ahead_is_left_alone(self):
        self.local(local_line(1) + local_line(2))
        self.incoming(line(1))
        rep = self.run_import()
        self.assertEqual((rep.created, rep.extended, rep.forked), ([], [], []))
        self.assertEqual((self.pdir / f"{SID}.jsonl").read_bytes(), local_line(1) + local_line(2))

    def test_divergence_forks_and_keeps_original(self):
        self.local(local_line(1) + local_line(5))
        self.incoming(line(1) + line(2))
        rep = self.run_import()
        self.assertEqual(len(rep.forked), 1)
        self.assertEqual((self.pdir / f"{SID}.jsonl").read_bytes(), local_line(1) + local_line(5))
        forks = [p for p in self.pdir.glob("*.jsonl") if p.stem != SID]
        self.assertEqual(len(forks), 1)
        data = forks[0].read_bytes()
        self.assertNotIn(SID.encode(), data)
        self.assertIn(forks[0].stem.encode(), data)
        self.assertIn(b'"n":2', data)

    def test_unchanged_divergence_does_not_fork_again(self):
        self.local(local_line(5))
        self.incoming(line(1))
        self.run_import()
        rep = self.run_import()
        self.assertEqual((rep.created, rep.extended, rep.forked), ([], [], []))
        self.assertEqual(len(list(self.pdir.glob("*.jsonl"))), 2)

    def test_later_growth_of_diverged_session_updates_the_fork(self):
        self.local(local_line(5))
        inc = self.incoming(line(1))
        self.run_import()
        inc.write_bytes(line(1) + line(2))
        os.utime(inc, (time.time() + 10, time.time() + 10))
        rep = self.run_import()
        self.assertEqual(len(rep.extended), 1)
        self.assertEqual(rep.forked, [])
        self.assertEqual(len(list(self.pdir.glob("*.jsonl"))), 2)

    def test_live_local_file_is_skipped_and_retried(self):
        self.local(local_line(1))
        self.incoming(line(1) + line(2))
        rep = self.run_import(now=time.time())
        self.assertEqual(rep.extended, [])
        self.assertEqual(len(rep.skipped_live), 1)
        self.assertEqual(len(self.run_import().extended), 1)

    def test_unknown_project_skipped(self):
        self.incoming(line(1), pid="nope")
        rep = self.run_import()
        self.assertEqual(rep.skipped_unknown, ["nope"])
        self.assertFalse(self.pdir.exists())

    def test_own_device_directory_is_ignored(self):
        self.incoming(line(1), dev="devB")
        self.assertEqual(self.run_import().created, [])

    def test_dry_run_changes_nothing(self):
        self.incoming(line(1))
        rep = self.run_import(dry_run=True)
        self.assertEqual(len(rep.created), 1)
        self.assertFalse(self.pdir.exists())
        self.assertEqual(read_json(self.state), {})

    def test_session_folder_is_copied(self):
        self.incoming(line(1))
        sub = self.exchange / "devA" / "app" / SID / "x"
        sub.mkdir(parents=True)
        (sub / "f.txt").write_bytes(b"hi")
        self.run_import()
        self.assertEqual((self.pdir / SID / "x" / "f.txt").read_bytes(), b"hi")

    def test_syncthing_dirs_are_ignored(self):
        (self.exchange / ".stfolder").mkdir(parents=True)
        self.assertEqual(self.run_import().created, [])


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m unittest tests.test_importer -v`
Expected: ImportError.

- [ ] **Step 3: Write the implementation** — `orca_sync/sessions/importer.py`

```python
"""Other devices' exchange folders -> local ~/.claude/projects (path-localised)."""
import shutil
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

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


def _local_project_dir(claude_home: Path, mapper, pid: str) -> Path:
    projects = claude_home / "projects"
    if projects.is_dir():
        for d in projects.iterdir():
            if d.is_dir() and mapper.id_for_encoded(d.name) == pid:
                return d
    return projects / mapper.encoded_for_id(pid)


def _localised(path: Path, root: str, old_sid: str = "", new_sid: str = ""):
    for line in iter_lines(path):
        line = localise_line(line, root)
        yield fork_line(line, old_sid, new_sid) if new_sid else line


def _normalised_local(path: Path, root: str, local_sid: str = "", incoming_sid: str = ""):
    for line in iter_lines(path):
        line = normalise_line(line, root)
        yield fork_line(line, local_sid, incoming_sid) if local_sid else line


def _copy_folder(src: Path, dst: Path) -> None:
    if src.is_dir():
        shutil.copytree(src, dst, dirs_exist_ok=True)


def import_sessions(claude_home, exchange, tmp_dir, own_device_id, mapper, manifest, device,
                    state_path, quiet_secs=30, now=None, dry_run=False) -> ImportReport:
    now = time.time() if now is None else now
    claude_home, exchange = Path(claude_home), Path(exchange)
    rep = ImportReport()
    if not exchange.is_dir():
        return rep
    state = read_json(state_path)
    seen = state.setdefault("seen", {})
    forks = state.setdefault("forks", {})
    for dev_dir in sorted(exchange.iterdir()):
        if (not dev_dir.is_dir() or dev_dir.name.startswith(".")
                or dev_dir.name == own_device_id):
            continue
        for pdir in sorted(dev_dir.iterdir()):
            if not pdir.is_dir() or pdir.name.startswith("."):
                continue
            pid = pdir.name
            project = manifest.get(pid)
            if project is None:
                rep.skipped_unknown.append(pid)
                continue
            root = device.local_path(project)
            local_dir = _local_project_dir(claude_home, mapper, pid)
            for inc in sorted(pdir.glob("*.jsonl")):
                st = inc.stat()
                key = f"{dev_dir.name}/{pid}/{inc.name}"
                sig = [st.st_size, st.st_mtime_ns]
                if seen.get(key) == sig:
                    continue
                if now - st.st_mtime < quiet_secs:
                    rep.skipped_live.append(key)
                    continue
                outcome = _import_one(inc, key, root, local_dir, forks, now, quiet_secs,
                                      tmp_dir, dry_run)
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


def _import_one(inc: Path, key: str, root: str, local_dir: Path, forks: dict,
                now: float, quiet_secs: int, tmp_dir, dry_run: bool) -> str:
    old_sid = inc.stem
    fork_sid = forks.get(key, "")
    target_sid = fork_sid or old_sid
    target = local_dir / f"{target_sid}.jsonl"
    src_folder = inc.parent / old_sid

    def write(dest_sid: str) -> None:
        dest = local_dir / f"{dest_sid}.jsonl"
        new = dest_sid if dest_sid != old_sid else ""
        write_atomic(tmp_dir, dest, _localised(inc, root, old_sid, new))
        _copy_folder(src_folder, local_dir / dest_sid)

    if not target.exists():
        if not dry_run:
            write(target_sid)
        return "created"
    if now - target.stat().st_mtime < quiet_secs:
        return "live"
    cmp_local = _normalised_local(target, root, fork_sid, old_sid if fork_sid else "")
    rel = relation(cmp_local, iter_lines(inc))
    if rel in ("equal", "behind"):
        return "same"
    if rel == "extends":
        if not dry_run:
            write(target_sid)
        return "extended"
    new_sid = str(uuid.uuid4())
    if not dry_run:
        forks[key] = new_sid
        write(new_sid)
    return "forked"
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m unittest tests.test_importer -v`
Expected: PASS (13 tests). If `test_later_growth_of_diverged_session_updates_the_fork` fails on the `os.utime` step, note that the incoming file's signature must differ from the stored one; the size change already guarantees this, and the `utime` only keeps its mtime in the past relative to `now`.

- [ ] **Step 5: Commit**

```bash
git add -A
git commit -m "feat: import sessions with extend/fork handling"
```

---

### Task 5: Orchestration, two-device integration test and watcher

**Files:**
- Create: `orca_sync/sessions/run.py`, `orca_sync/watch.py`, `tests/test_sessions_sync.py`

**Interfaces:**
- Consumes: `export_sessions`, `import_sessions`, `Paths`, `Manifest`, `Device`, `PathMapper`, `sync.sync_once`.
- Produces:
  - `run.load_device(paths) -> Device` (generates and persists `device_id` if missing).
  - `run.sessions_sync(paths, dry_run=False, now=None, quiet_secs=30) -> tuple[ExportReport, ImportReport]` (export first, then import).
  - `watch.run_watch(paths, interval=30, config_every=600, with_config=True, iterations=None, sleep=time.sleep, log=print) -> None`.

- [ ] **Step 1: Write the failing test** — `tests/test_sessions_sync.py`

```python
import os
import tempfile
import time
import unittest
from pathlib import Path
from orca_sync.pathmap import Device, Manifest, Project, encode_path
from orca_sync.sessions.run import load_device, sessions_sync
from orca_sync.sync import Paths
from orca_sync.watch import run_watch

SID = "22222222-2222-2222-2222-222222222222"
WIN_ROOT = r"C:\Users\a\app"
POSIX_ROOT = "/home/b/app"


def make(tmp: Path, name: str, root: str, exchange: Path) -> Paths:
    home, base = tmp / name / "claude", tmp / name / "orca-sync"
    (base / "repo").mkdir(parents=True)
    home.mkdir(parents=True)
    paths = Paths(home, base, exchange)
    Manifest([Project("app")]).save(paths.manifest)
    Device("x", {"app": root}).save(paths.device)
    return paths


def win_line(n):
    return (rb'{"sessionId":"' + SID.encode() + rb'","cwd":"C:\\Users\\a\\app\\src","n":'
            + str(n).encode() + b"}\n")


def posix_line(n):
    return (b'{"sessionId":"' + SID.encode() + b'","cwd":"/home/b/app/src","n":'
            + str(n).encode() + b"}\n")


class TwoDeviceSessionTests(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.tmp = Path(self._t.name)
        self.addCleanup(self._t.cleanup)
        self.ex = self.tmp / "exchange"  # stands in for the Syncthing-shared folder
        self.a = make(self.tmp, "a", WIN_ROOT, self.ex)
        self.b = make(self.tmp, "b", POSIX_ROOT, self.ex)
        self.fa = self.a.claude_home / "projects" / encode_path(WIN_ROOT) / f"{SID}.jsonl"
        self.fb = self.b.claude_home / "projects" / encode_path(POSIX_ROOT) / f"{SID}.jsonl"
        self.fa.parent.mkdir(parents=True)
        self.later = time.time() + 3600

    def sync(self, paths, **kw):
        return sessions_sync(paths, now=self.later, **kw)

    def test_device_ids_are_generated_and_distinct(self):
        self.assertNotEqual(load_device(self.a).device_id, load_device(self.b).device_id)
        self.assertEqual(Device.load(self.a.device).device_id, load_device(self.a).device_id)

    def test_session_travels_windows_to_posix_and_back(self):
        self.fa.write_bytes(win_line(1) + win_line(2))
        self.sync(self.a)
        self.sync(self.b)
        self.assertEqual(self.fb.read_bytes(), posix_line(1) + posix_line(2))
        self.fb.write_bytes(self.fb.read_bytes() + posix_line(3))
        self.sync(self.b)
        self.sync(self.a)
        self.assertEqual(self.fa.read_bytes(), win_line(1) + win_line(2) + win_line(3))

    def test_both_devices_appending_forks_without_losing_either(self):
        self.fa.write_bytes(win_line(1))
        self.sync(self.a)
        self.sync(self.b)
        self.fa.write_bytes(win_line(1) + win_line(2))
        self.fb.write_bytes(self.fb.read_bytes() + posix_line(9))
        self.sync(self.a)
        self.sync(self.b)
        self.assertEqual(self.fb.read_bytes(), posix_line(1) + posix_line(9))
        forks = [p for p in self.fb.parent.glob("*.jsonl") if p.stem != SID]
        self.assertEqual(len(forks), 1)
        self.assertIn(b'"n":2', forks[0].read_bytes())

    def test_dry_run_writes_nothing(self):
        self.fa.write_bytes(win_line(1))
        self.sync(self.a, dry_run=True)
        self.assertFalse(self.ex.exists())

    def test_watch_runs_requested_iterations_and_logs_changes(self):
        self.fa.write_bytes(win_line(1))
        hour_ago = time.time() - 3600
        os.utime(self.fa, (hour_ago, hour_ago))  # past the 30 s quiet period
        logs, sleeps = [], []
        run_watch(self.a, with_config=False, iterations=2, sleep=sleeps.append, log=logs.append)
        self.assertEqual(sleeps, [30])  # slept between the two iterations only
        self.assertEqual(len(logs), 1)  # the second pass found nothing new
        self.assertTrue(logs[0].startswith("sessions: exported 1"))


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m unittest tests.test_sessions_sync -v`
Expected: ImportError.

- [ ] **Step 3: Write the implementation**

`orca_sync/sessions/run.py`:
```python
from ..pathmap import Device, Manifest, PathMapper
from .export import export_sessions
from .importer import import_sessions


def load_device(paths) -> Device:
    device = Device.load(paths.device)
    if device.ensure_id():
        device.save(paths.device)
    return device


def sessions_sync(paths, dry_run=False, now=None, quiet_secs=30):
    manifest = Manifest.load(paths.manifest)
    device = load_device(paths)
    mapper = PathMapper(manifest, device)
    exp = export_sessions(paths.claude_home, paths.exchange, paths.tmp_dir, device.device_id,
                          mapper, manifest, device, max_age_days=device.max_age_days,
                          quiet_secs=quiet_secs, now=now, dry_run=dry_run)
    imp = import_sessions(paths.claude_home, paths.exchange, paths.tmp_dir, device.device_id,
                          mapper, manifest, device, paths.import_state,
                          quiet_secs=quiet_secs, now=now, dry_run=dry_run)
    return exp, imp
```

`orca_sync/watch.py`:
```python
import time

from .sessions.run import sessions_sync
from .sync import sync_once


def run_watch(paths, interval=30, config_every=600, with_config=True, iterations=None,
              sleep=time.sleep, log=print) -> None:
    last_config = 0.0
    n = 0
    while iterations is None or n < iterations:
        if with_config and time.time() - last_config >= config_every:
            try:
                rep = sync_once(paths)
                if rep.pushed or rep.pulled:
                    log(f"config: pushed {len(rep.pushed)}, pulled {len(rep.pulled)}")
            except Exception as e:  # keep the loop alive on network/git errors
                log(f"config sync failed: {e}")
            last_config = time.time()
        try:
            exp, imp = sessions_sync(paths)
            changed = len(exp.exported) + len(imp.created) + len(imp.extended) + len(imp.forked)
            if changed:
                log(f"sessions: exported {len(exp.exported)}, created {len(imp.created)}, "
                    f"extended {len(imp.extended)}, forked {len(imp.forked)}")
        except Exception as e:
            log(f"session sync failed: {e}")
        n += 1
        if iterations is None or n < iterations:
            sleep(interval)
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m unittest discover -s tests -v`
Expected: all PASS. The Windows→POSIX round trip test proves path translation, the extend rule and the fork rule end to end.

- [ ] **Step 5: Commit**

```bash
git add -A
git commit -m "feat: session sync orchestration and watcher"
```

---

### Task 6: CLI, doctor, README and manual smoke test

**Files:**
- Create: `orca_sync/doctor.py`
- Modify: `orca_sync/cli.py`, `README.md`

**Interfaces:**
- Consumes: `sessions_sync`, `run_watch`, `Paths`, `Manifest`, `load_device`.
- Produces: `doctor.run_doctor(paths) -> list[tuple[bool, str]]`; CLI commands `sessions-sync [--dry-run]`, `watch [--interval N] [--config-every N] [--no-config]`, `doctor`, and global option `--exchange DIR`.

- [ ] **Step 1: Write `orca_sync/doctor.py`**

```python
from .pathmap import Manifest
from .sessions.run import load_device


def run_doctor(paths) -> list[tuple[bool, str]]:
    checks = []
    ex = paths.exchange
    checks.append((ex.is_dir(), f"exchange folder exists: {ex}"))
    checks.append(((ex / ".stfolder").is_dir(),
                   "Syncthing marker (.stfolder) present: share this folder in Syncthing"))
    checks.append((paths.device.is_file(), "device.json exists (run `init` first)"))
    if paths.device.is_file():
        checks.append((bool(load_device(paths).device_id), "device id set"))
    n = len(Manifest.load(paths.manifest).projects) if paths.manifest.is_file() else 0
    checks.append((n > 0, f"{n} project(s) registered (run `add-project`)"))
    return checks
```

- [ ] **Step 2: Modify `orca_sync/cli.py`**

Add imports at the top:
```python
from .doctor import run_doctor
from .sessions.run import sessions_sync
from .watch import run_watch
```
Add the global option next to `--root`:
```python
    ap.add_argument("--exchange", default=None)
```
Register the new commands after `sub.add_parser("bootstrap")`:
```python
    p = sub.add_parser("sessions-sync")
    p.add_argument("--dry-run", action="store_true")

    p = sub.add_parser("watch")
    p.add_argument("--interval", type=int, default=30)
    p.add_argument("--config-every", type=int, default=600)
    p.add_argument("--no-config", action="store_true")

    sub.add_parser("doctor")
```
Change the `Paths(...)` construction to:
```python
    paths = Paths(Path(a.claude_home), Path(a.root), Path(a.exchange) if a.exchange else None)
```
Add branches inside the `try` after the `bootstrap` branch:
```python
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
        elif a.cmd == "doctor":
            ok = True
            for good, msg in run_doctor(paths):
                print(("[ok]   " if good else "[todo] ") + msg)
                ok = ok and good
            return 0 if ok else 1
```

- [ ] **Step 3: Update `README.md`** — add before "## Cross-OS notes":

````markdown
## Sessions (needs Syncthing)
Sessions are synced device to device through a shared folder; nothing goes to the cloud.
1. Install [Syncthing](https://syncthing.net/) on every device and add the devices to each other.
2. Share the folder `~/.orca-sync/exchange` (send & receive) in Syncthing on every device.
3. Register your projects on every device (`add-project`, then `sync`) so ids map to local paths.
4. Run `python -m orca_sync doctor`, then `python -m orca_sync sessions-sync --dry-run`.
5. Keep it running: `python -m orca_sync watch` (every 30 s; config every 10 min, `--no-config` to skip).

Only the last 60 days of sessions are synced (`max_age_days` in `~/.orca-sync/device.json`).
Only the `cwd` field of session lines is path-translated; paths inside message text stay as written.
If two devices continue the same session, the other copy is imported as a separate forked session.
````

- [ ] **Step 4: Run the full suite**

Run: `python -m unittest discover -s tests -v`
Expected: all PASS.

- [ ] **Step 5: Manual smoke test with throwaway folders (no real data touched)**

```bash
cd /c/Users/COMPUTER/orca/projects/orca-sync
S=$(mktemp -d)
mkdir -p "$S/h/projects" "$S/root/repo" "$S/ex"
echo '{"projects":[{"id":"app","remote":"","branch":"main"}]}' > "$S/root/repo/projects.json"
echo '{"base_dir":"'"$S"'/p","overrides":{}}' > "$S/root/device.json"
mkdir -p "$S/h/projects/enc" 
python -m orca_sync --claude-home "$S/h" --root "$S/root" --exchange "$S/ex" doctor
python -m orca_sync --claude-home "$S/h" --root "$S/root" --exchange "$S/ex" sessions-sync --dry-run
```
Expected: `doctor` lists `[todo]` for the Syncthing marker and exits 1; `sessions-sync --dry-run` prints `exported 0, created 0, extended 0, forked 0, live-skipped 0` and a `skipped unregistered project: enc` line.

- [ ] **Step 6: Dry-run against the real `~/.claude` (read-only), then stop for user review**

```bash
python -m orca_sync --root "$S/root" --exchange "$S/ex" sessions-sync --dry-run
```
Expected: a count of sessions that *would* be exported (only for registered projects, so likely 0 until `add-project` is run on the real root) and a list of unregistered project folders. Review before the first real run; do not run without `--dry-run` until the user confirms.

- [ ] **Step 7: Commit**

```bash
git add -A
git commit -m "feat: sessions-sync, watch and doctor commands; Syncthing docs"
```

---

## Self-Review (spec coverage)

- Exchange folder with single-writer device directories: Tasks 3, 4 (`exchange/<device-id>/`), `Paths.exchange` (Task 2).
- Export with `cwd` normalisation, quiet period, atomic write, signature skip, session sub-folders: Task 3 (+ Task 1).
- Import: create, extend-by-prefix, fork on divergence, live skip, unknown project skip, never deletes: Task 4. Fork follow-up (no fork storm) is covered by `forks` state and its test.
- Watcher (30 s sessions, 10 min config): Task 5.
- Syncthing setup docs and `doctor`: Task 6.
- `max_age_days` (60, configurable in `device.json`): Task 2 (`Device`), used in Task 5 (`sessions_sync`).
- Dry-run everywhere: Tasks 3, 4, 5, 6.
- Open questions 1 and 2 of the spec (Claude resuming a session under a different folder name; Orca's session list picking up imported sessions) cannot be settled by unit tests; they need a manual cross-device check by the user after the first real run. `history.jsonl` stays out of scope.
- Type consistency: report dataclasses (`ExportReport`, `ImportReport`) and function signatures match between Tasks 3, 4, 5 and 6; keys are `"<project-id>/<sid>.jsonl"` for export and `"<device>/<project-id>/<sid>.jsonl"` for import.
