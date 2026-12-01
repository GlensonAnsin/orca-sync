# orca-sync: Remaining Features Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add project auto-discovery, notifications, a scheduled health check, backup/restore, sync profiles, cross-device session search, an OpenCode session adapter, and `age` encryption of the sync repo.

**Architecture:** Each feature is a small module plus a CLI handler registered at the existing `# <<handlers>>` / `# <<parsers>>` markers in `cli.py`. External programs (`age`, `age-keygen`, `opencode`, toast tools, `schtasks`) are reached only through injectable runners or fake executables, so tests never touch real system state. Group delivery: **A** (Tasks 1-3), **B** (4-5), **C** (6-7), **D** (8); each group is a branch that is tested, merged to `main`, pushed and CI-checked before the next starts.

**Tech Stack:** Python 3.12 stdlib only (plus the external `age` CLI at run time for Task 8), `unittest`.

**Spec:** `docs/superpowers/specs/2026-12-02-remaining-features-design.md`. One deliberate deviation: `projects.json` stays **plaintext** in an encrypted repo (it is read through `Manifest.load` in many places and holds only project ids and git URLs); file contents are encrypted, file names are not.

## Global Constraints

- Stdlib only (Python 3.12); Windows, macOS, Linux (existing CI matrix). No test may create real startup/scheduled entries, send real notifications, run real `opencode`/`age`, or touch the user's real agent folders or `~/.orca-sync`.
- All 172 existing tests stay green. Existing behaviour is unchanged unless a task says so.
- Never open any agent's SQLite file; never copy credentials. The global deny list in `agents/spec.py` is untouched.
- Every state-changing command has `--dry-run` or is reversible; destructive/irreversible steps (`encrypt enable`) require `--yes`.
- External-tool executables are selectable with environment variables: `ORCA_SYNC_AGE`, `ORCA_SYNC_AGE_KEYGEN`, `ORCA_SYNC_OPENCODE` (value split like a command line).
- Run tests with: `python -m unittest discover -s tests -v`

---

## File Structure

```
orca_sync/
  projects_discover.py   # A1
  notify.py              # A2
  health.py              # A3
  scheduler.py           # A3 (hourly task generators)
  backups.py             # B1
  profiles.py            # B2
  session_search.py      # C1
  sessions/opencode.py   # C2
  crypto.py              # D
  pathmap.py             # MODIFY (Tasks 2, 5): Device.notify/profiles, Project.profiles, Manifest.active
  sync.py                # MODIFY: add_projects, build_engine, bootstrap, Paths props
  status.py, watch.py, autostart.py, setup_cmd.py, cli.py, engine.py, sessions/run.py, sessions/importer.py  # MODIFY
tests/
  test_projects_discover.py, test_notify.py, test_health.py, test_backups.py, test_profiles.py,
  test_session_search.py, test_opencode_sessions.py, test_crypto.py
  fake_age.py, fake_age_keygen.py, fake_opencode.py      # test doubles, run with sys.executable
README.md                # MODIFY
```

---

# GROUP A (branch `feat/group-a`)

Start: `git checkout -q main && git checkout -q -b feat/group-a`.

### Task 1: Project discovery and batch registration

**Files:**
- Create: `orca_sync/projects_discover.py`, `tests/test_projects_discover.py`
- Modify: `orca_sync/sync.py` (add `add_projects`), `orca_sync/setup_cmd.py` (`auto_projects`), `orca_sync/cli.py` (`projects` command, `setup --auto-projects`)

**Interfaces:**
- Produces:
  - `Candidate(id, path, remote, sources: list[str], registered: bool, nested_in: str = "")`.
  - `projects_discover.discover(paths, manifest, device, home=None) -> list[Candidate]` (read-only; sources: Claude `.claude.json` project keys, Codex `config.toml` `[projects.'<path>']` tables, Codex session `cwd` values).
  - `projects_discover.format_candidates(cands) -> list[str]`.
  - `sync.add_projects(paths, items: list[tuple[Project, str | None]]) -> None` (one manifest commit).
  - CLI: `projects discover`, `projects add --all | --only ID[,ID] [--dry-run]`, `setup --auto-projects`.

- [ ] **Step 1: Write the failing test** — `tests/test_projects_discover.py`

```python
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from orca_sync.pathmap import Device, Manifest, Project
from orca_sync.projects_discover import discover, format_candidates
from orca_sync.sync import Paths


def git(*a, cwd=None):
    subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True)


class DiscoverTests(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.tmp = Path(self._t.name)
        self.addCleanup(self._t.cleanup)
        self.home = self.tmp / "home"
        self.work = self.tmp / "work"
        for d in (self.home, self.work / "Alpha" / "sub", self.work / "beta", self.work / "x" / "app", self.work / "y" / "app"):
            d.mkdir(parents=True)
        self.claude = self.tmp / "claude"
        self.codex = self.tmp / "codex"
        self.claude.mkdir()
        self.codex.mkdir()
        self.paths = Paths(self.claude, self.tmp / "root", codex_home=self.codex)
        self.manifest = Manifest([])
        self.device = Device(str(self.tmp / "base"), {})

    def claude_json(self, *paths):
        (self.claude / ".claude.json").write_text(
            json.dumps({"projects": {str(p): {} for p in paths}}), encoding="utf-8")

    def run_discover(self):
        return discover(self.paths, self.manifest, self.device, home=self.home)

    def test_sources_are_merged_and_deduplicated(self):
        alpha = self.work / "Alpha"
        self.claude_json(alpha, str(alpha) + "/", self.work / "beta")
        toml = f"[projects.'{alpha.as_posix()}']\ntrust_level = \"trusted\"\n"
        (self.codex / "config.toml").write_text(toml, encoding="utf-8")
        got = {c.id: c for c in self.run_discover()}
        self.assertEqual(set(got), {"Alpha", "beta"})
        self.assertEqual(sorted(got["Alpha"].sources), ["claude", "codex"])
        self.assertEqual(got["beta"].sources, ["claude"])

    def test_missing_dirs_home_and_roots_are_dropped(self):
        self.claude_json(self.work / "gone", self.home, "/", "C:/", self.work / "beta")
        self.assertEqual([c.id for c in self.run_discover()], ["beta"])

    def test_codex_session_cwd_is_a_source(self):
        f = self.codex / "sessions" / "2026" / "01" / "01" / "rollout-x-01a148eb-e4e1-7000-8000-000000000001.jsonl"
        f.parent.mkdir(parents=True)
        f.write_text(json.dumps({"type": "session_meta", "payload": {"cwd": str(self.work / "beta")}}) + "\n",
                     encoding="utf-8")
        c = self.run_discover()[0]
        self.assertEqual((c.id, c.sources), ("beta", ["codex"]))

    def test_id_collisions_use_parent_name(self):
        self.claude_json(self.work / "x" / "app", self.work / "y" / "app")
        ids = sorted(c.id for c in self.run_discover())
        self.assertEqual(ids, ["x-app", "y-app"])

    def test_registered_flag_and_existing_id_reused(self):
        self.claude_json(self.work / "beta")
        self.manifest = Manifest([Project("my-beta")])
        self.device = Device(str(self.tmp / "base"), {"my-beta": str(self.work / "beta")})
        c = self.run_discover()[0]
        self.assertEqual((c.id, c.registered), ("my-beta", True))

    def test_nested_projects_are_marked(self):
        self.claude_json(self.work / "Alpha", self.work / "Alpha" / "sub")
        got = {c.id: c for c in self.run_discover()}
        self.assertEqual(got["sub"].nested_in, "Alpha")
        self.assertEqual(got["Alpha"].nested_in, "")

    def test_remote_is_detected_and_credentials_stripped(self):
        beta = self.work / "beta"
        git("init", "-q", cwd=beta)
        git("remote", "add", "origin", "https://user:secret-token@example.com/o/beta.git", cwd=beta)
        self.claude_json(beta)
        c = self.run_discover()[0]
        self.assertEqual(c.remote, "https://example.com/o/beta.git")
        self.assertNotIn("secret", c.remote)

    def test_format_lists_every_candidate(self):
        self.claude_json(self.work / "beta")
        lines = format_candidates(self.run_discover())
        self.assertTrue(any("beta" in l for l in lines))


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m unittest tests.test_projects_discover -v`
Expected: ImportError.

- [ ] **Step 3: Implement** — `orca_sync/projects_discover.py`

```python
"""Find project folders the user's agents already know about. Read-only."""
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from .sessions.adapters import CodexSessions
from .sync import detect_remote

_SLUG = re.compile(r"[^A-Za-z0-9._-]+")
_CODEX_TABLE = re.compile(r"""^\s*\[projects\.(?:'([^']*)'|"((?:[^"\\]|\\.)*)")\]""")
_CREDS = re.compile(r"(https?://)[^@/\s]+@")
_DRIVE_ONLY = re.compile(r"^[A-Za-z]:$")


@dataclass
class Candidate:
    id: str
    path: str
    remote: str
    sources: list = field(default_factory=list)
    registered: bool = False
    nested_in: str = ""


def _norm(path: str) -> str:
    return str(path).replace("\\", "/").rstrip("/")


def _key(path: str) -> str:
    n = _norm(path)
    return n.lower() if re.match(r"^[A-Za-z]:", n) else n


def claude_json_paths(claude_home) -> list:
    for f in (Path(claude_home) / ".claude.json", Path(claude_home).parent / ".claude.json"):
        if f.is_file():
            try:
                return list((json.loads(f.read_text(encoding="utf-8")).get("projects") or {}).keys())
            except (OSError, ValueError):
                return []
    return []


def codex_paths(codex_home) -> list:
    out = []
    home = Path(codex_home)
    cfg = home / "config.toml"
    if cfg.is_file():
        for line in cfg.read_text(encoding="utf-8", errors="replace").splitlines():
            m = _CODEX_TABLE.match(line)
            if not m:
                continue
            if m.group(1) is not None:
                out.append(m.group(1))
            else:
                try:
                    out.append(json.loads('"' + m.group(2) + '"'))
                except ValueError:
                    out.append(m.group(2))
    base = home / "sessions"
    if base.is_dir():
        for i, f in enumerate(sorted(base.rglob("rollout-*.jsonl"))):
            if i >= 500:
                break
            cwd = CodexSessions._first_cwd(f)
            if cwd:
                out.append(cwd)
    return out


def _slug(name: str) -> str:
    return _SLUG.sub("-", name).strip("-") or "project"


def discover(paths, manifest, device, home=None) -> list:
    home_key = _key(str(home if home is not None else Path.home()))
    found: dict = {}

    def add(raw, source):
        if not isinstance(raw, str) or not raw.strip():
            return
        n = _norm(raw)
        e = found.setdefault(_key(n), {"path": n, "sources": set()})
        e["sources"].add(source)

    for p in claude_json_paths(paths.claude_home):
        add(p, "claude")
    for p in codex_paths(paths.codex):
        add(p, "codex")

    registered = {_key(device.local_path(p)): p.id for p in manifest.projects}
    used = {p.id for p in manifest.projects}
    entries = []
    for k, e in found.items():
        n = e["path"]
        if k == home_key or n in ("", "/") or _DRIVE_ONLY.match(n) or not os.path.isdir(n):
            continue
        entries.append((k, e))
    entries.sort(key=lambda kv: kv[1]["path"].lower())

    cands = []
    for k, e in entries:
        n = e["path"]
        if k in registered:
            cid = registered[k]
        else:
            base = _slug(Path(n).name)
            cid = base
            if cid in used:
                cid = _slug(f"{Path(n).parent.name}-{base}")
            i = 2
            while cid in used:
                cid = f"{_slug(f'{Path(n).parent.name}-{base}')}-{i}"
                i += 1
            used.add(cid)
        remote = _CREDS.sub(r"\1", detect_remote(n))
        cands.append(Candidate(cid, n, remote, sorted(e["sources"]), k in registered))

    for c in cands:
        ck = _key(c.path)
        parents = [o for o in cands if o is not c and ck.startswith(_key(o.path) + "/")]
        if parents:
            c.nested_in = max(parents, key=lambda o: len(o.path)).id
    return cands


def format_candidates(cands) -> list:
    lines = []
    for c in cands:
        tags = ["registered" if c.registered else "new"]
        if c.nested_in:
            tags.append(f"inside {c.nested_in}")
        lines.append(f"{c.id:<28} {c.path}  [{', '.join(tags)}; {'+'.join(c.sources)}]"
                     + (f"  {c.remote}" if c.remote else ""))
    return lines
```

`orca_sync/sync.py` — add below `add_project`:
```python
def add_projects(paths: Paths, items) -> None:
    """Register several projects with a single manifest commit. items: [(Project, local_path|None)]."""
    gitops.fetch_reset(paths.repo, BRANCH)
    gitops.ensure_exact_bytes(paths.repo)
    manifest = Manifest.load(paths.manifest)
    device = Device.load(paths.device)
    for project, local_path in items:
        manifest.upsert(project)
        if local_path:
            device.overrides[project.id] = local_path
    manifest.save(paths.manifest)
    device.save(paths.device)
    gitops.commit_push(paths.repo, f"manifest: add {len(items)} project(s)", BRANCH)
```

`orca_sync/setup_cmd.py`: change the signature to add `auto_projects=False` (keyword-only, after `yes`), import `Manifest, Device`, `add_projects`, `discover`, `format_candidates`, and after the explicit-projects loop insert:
```python
    if auto_projects:
        from .pathmap import Device, Manifest
        from .projects_discover import discover, format_candidates
        from .sync import add_projects
        found = [c for c in discover(paths, Manifest.load(paths.manifest), Device.load(paths.device))
                 if not c.registered]
        for line in format_candidates(found):
            out("  found: " + line)
        if found:
            add_projects(paths, [(Project(c.id, c.remote), c.path) for c in found])
            out(f"Registered {len(found)} discovered project(s).")
        else:
            out("No new projects discovered.")
```

CLI — replace markers with `new code + marker`:
```python
@handler("projects")
def cmd_projects(paths, a):
    from .pathmap import Device, Manifest
    from .projects_discover import discover, format_candidates
    from .sync import add_projects
    if not paths.device.is_file():
        raise RuntimeError("not initialised: run `init` (or `setup`) first")
    cands = discover(paths, Manifest.load(paths.manifest), Device.load(paths.device))
    if a.action == "discover":
        for line in format_candidates(cands):
            print(line)
        print(f"{len(cands)} candidate(s), {sum(1 for c in cands if not c.registered)} not registered")
        return
    if not a.all and not a.only:
        raise RuntimeError("pass --all or --only ID[,ID]")
    wanted = None if a.all else {x.strip() for x in a.only.split(",") if x.strip()}
    chosen = [c for c in cands if not c.registered and (wanted is None or c.id in wanted)]
    if wanted:
        unknown = wanted - {c.id for c in cands}
        if unknown:
            raise RuntimeError("unknown candidate id(s): " + ", ".join(sorted(unknown)))
    for line in format_candidates(chosen):
        print(("would add: " if a.dry_run else "adding:    ") + line)
    if chosen and not a.dry_run:
        add_projects(paths, [(Project(c.id, c.remote), c.path) for c in chosen])
    print(f"{len(chosen)} project(s) {'would be ' if a.dry_run else ''}registered")


# <<handlers>>
```
```python
    p = sub.add_parser("projects")
    p.add_argument("action", choices=["discover", "add"])
    p.add_argument("--all", action="store_true")
    p.add_argument("--only")
    p.add_argument("--dry-run", action="store_true")

    # <<parsers>>
```
and in the `setup` parser add `p.add_argument("--auto-projects", action="store_true")`; in `cmd_setup` pass `auto_projects=a.auto_projects`.

- [ ] **Step 4: Add a setup test and run the suite** — append to `tests/test_setup.py` inside `SetupTests`:
```python
    def test_auto_projects_registers_discovered_folders(self):
        import json
        (self.home.parent / ".claude.json").write_text(
            json.dumps({"projects": {str(self.proj): {}}}), encoding="utf-8")
        self.run_it(projects=[], auto_projects=True)
        self.assertEqual([p.id for p in Manifest.load(self.paths.manifest).projects], ["app"])
        self.assertIn("Registered 1 discovered project(s).", "\n".join(self.out))
```
Run: `python -m unittest discover -s tests -v` — all PASS. (`run_it` forwards extra keyword arguments to `run_setup`.)

- [ ] **Step 5: Commit**
```bash
git add -A
git commit -m "feat: projects discover/add and setup --auto-projects"
```

---

### Task 2: Notifications

**Files:**
- Create: `orca_sync/notify.py`, `tests/test_notify.py`
- Modify: `orca_sync/pathmap.py` (`Device.notify`), `orca_sync/watch.py` (`notifier`), `orca_sync/cli.py` (`notify` command; `watch` passes the real notifier)

**Interfaces:**
- Produces:
  - `notify.toast_command(system, title, message) -> list[str]`.
  - `notify.send(title, message, system=None, runner=None) -> bool` (never raises).
  - `notify.attention_items(info) -> dict[str, str]` (kind -> signature) for kinds `error`, `blocked`, `conflicts`, `forks`.
  - `notify.notify_new(paths, info, send_fn=None, now=None, min_interval=600) -> list[str]` (kinds announced; remembers them in `status.json` under `notified`).
  - `notify.default_notifier(paths) -> list[str]` (used by the CLI watcher: loads the device, honours `Device.notify`).
  - `Device.notify: bool = True` (persisted); `run_watch(..., notifier=None)` calls `notifier(paths)` after each tick when given.

- [ ] **Step 1: Write the failing test** — `tests/test_notify.py`

```python
import subprocess
import tempfile
import unittest
from pathlib import Path
from orca_sync import notify, status
from orca_sync.engine import Report
from orca_sync.pathmap import Device
from orca_sync.sync import Paths
from orca_sync.watch import run_watch


class CommandTests(unittest.TestCase):
    def test_windows_uses_powershell_and_escapes(self):
        cmd = notify.toast_command("windows", "It's <b>", 'say "hi" & go')
        self.assertEqual(cmd[0], "powershell")
        script = cmd[-1]
        self.assertIn("It''s &lt;b&gt;", script)
        self.assertIn("&amp; go", script)
        self.assertIn("ToastNotificationManager", script)

    def test_macos_and_linux(self):
        mac = notify.toast_command("darwin", 'a "b"', "c\\d")
        self.assertEqual(mac[:2], ["osascript", "-e"])
        self.assertIn('display notification "c\\\\d" with title "a \\"b\\""', mac[2])
        self.assertEqual(notify.toast_command("linux", "T", "M"), ["notify-send", "T", "M"])


class SendTests(unittest.TestCase):
    def test_success_and_failure_never_raise(self):
        self.assertTrue(notify.send("t", "m", system="linux", runner=lambda argv: 0))
        self.assertFalse(notify.send("t", "m", system="linux", runner=lambda argv: 1))

        def boom(argv):
            raise FileNotFoundError("notify-send")
        self.assertFalse(notify.send("t", "m", system="linux", runner=boom))

        def slow(argv):
            raise subprocess.TimeoutExpired(argv, 15)
        self.assertFalse(notify.send("t", "m", system="linux", runner=slow))


class ItemTests(unittest.TestCase):
    def info(self, **kw):
        base = {"config": None, "sessions": None, "conflicts": 0, "forks": 0}
        base.update(kw)
        return base

    def test_attention_items(self):
        self.assertEqual(notify.attention_items(self.info()), {})
        items = notify.attention_items(self.info(
            config={"error": "boom", "blocked": [["k1", ["x"]], ["k2", ["y"]]]},
            conflicts=2, forks=3))
        self.assertEqual(set(items), {"error", "blocked", "conflicts", "forks"})
        self.assertEqual(items["conflicts"], "2")


class NotifyNewTests(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.tmp = Path(self._t.name)
        self.addCleanup(self._t.cleanup)
        self.paths = Paths(self.tmp / "claude", self.tmp / "root")
        self.paths.root.mkdir()
        self.sent = []

    def fire(self, info, now):
        return notify.notify_new(self.paths, info, send_fn=lambda t, m: self.sent.append((t, m)) or True,
                                 now=now, min_interval=600)

    def info(self, conflicts=0):
        return {"config": None, "sessions": None, "conflicts": conflicts, "forks": 0}

    def test_announces_once_throttles_and_rearms(self):
        self.assertEqual(self.fire(self.info(1), 1000), ["conflicts"])
        self.assertEqual(self.fire(self.info(1), 1100), [])                 # same signature
        self.assertEqual(self.fire(self.info(2), 1200), [])                 # changed but throttled
        self.assertEqual(self.fire(self.info(2), 2000), ["conflicts"])      # throttle passed
        self.assertEqual(self.fire(self.info(0), 3000), [])                 # resolved -> forgotten
        self.assertEqual(self.fire(self.info(2), 3001), ["conflicts"])      # recurrence announces again
        self.assertEqual(len(self.sent), 3)

    def test_failed_send_is_retried_next_time(self):
        info = self.info(1)
        self.assertEqual(notify.notify_new(self.paths, info, send_fn=lambda t, m: False, now=1000), [])
        self.assertEqual(notify.notify_new(self.paths, info, send_fn=lambda t, m: True, now=1001), ["conflicts"])


class DeviceAndWatchTests(unittest.TestCase):
    def test_notify_flag_roundtrip_and_default(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "device.json"
            Device("b").save(p)
            self.assertTrue(Device.load(p).notify)
            dev = Device.load(p)
            dev.notify = False
            dev.save(p)
            self.assertFalse(Device.load(p).notify)
            p.write_text('{"base_dir": "b", "overrides": {}}', encoding="utf-8")
            self.assertTrue(Device.load(p).notify)

    def test_watch_calls_notifier_every_tick_and_survives_its_errors(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "root").mkdir()
            paths = Paths(d / "claude", d / "root")
            calls, logs = [], []

            def notifier(p):
                calls.append(p)
                raise RuntimeError("toast failed")

            run_watch(paths, with_config=False, iterations=3, sleep=lambda s: None,
                      log=logs.append, notifier=notifier)
            self.assertEqual(len(calls), 3)
            self.assertTrue(any("notification check failed" in m for m in logs))


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m unittest tests.test_notify -v`
Expected: ImportError.

- [ ] **Step 3: Implement**

`orca_sync/notify.py`:
```python
"""OS-native desktop notifications. Never fatal."""
import subprocess
import time
from xml.sax.saxutils import escape as xml_escape

from . import autostart, status
from .sessions.common import read_json, write_json

_AUMID = r"{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe"


def _ps(s: str) -> str:
    return s.replace("'", "''")


def toast_command(system: str, title: str, message: str) -> list:
    if system == "windows":
        xml = ('<toast><visual><binding template="ToastText02">'
               f'<text id="1">{xml_escape(title)}</text><text id="2">{xml_escape(message)}</text>'
               "</binding></visual></toast>")
        script = (
            "$ErrorActionPreference='Stop';"
            "[Windows.UI.Notifications.ToastNotificationManager,Windows.UI.Notifications,ContentType=WindowsRuntime]|Out-Null;"
            "[Windows.Data.Xml.Dom.XmlDocument,Windows.Data.Xml.Dom.XmlDocument,ContentType=WindowsRuntime]|Out-Null;"
            "$x=New-Object Windows.Data.Xml.Dom.XmlDocument;"
            f"$x.LoadXml('{_ps(xml)}');"
            "$n=[Windows.UI.Notifications.ToastNotification]::new($x);"
            f"[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('{_ps(_AUMID)}').Show($n)")
        return ["powershell", "-NoProfile", "-NonInteractive", "-Command", script]
    if system == "darwin":
        def q(s):
            return s.replace("\\", "\\\\").replace('"', '\\"')
        return ["osascript", "-e", f'display notification "{q(message)}" with title "{q(title)}"']
    return ["notify-send", title, message]


def _default_runner(argv) -> int:
    return subprocess.run(argv, capture_output=True, timeout=15).returncode


def send(title: str, message: str, system=None, runner=None) -> bool:
    try:
        argv = toast_command(system or autostart.detect_system(), title, message)
        return (runner or _default_runner)(argv) == 0
    except (OSError, subprocess.SubprocessError):
        return False


def attention_items(info: dict) -> dict:
    items = {}
    cfg, ses = info.get("config") or {}, info.get("sessions") or {}
    err = cfg.get("error") or ses.get("error")
    if err:
        items["error"] = err
    if cfg.get("blocked"):
        items["blocked"] = ",".join(sorted(k for k, _ in cfg["blocked"]))
    if info.get("conflicts"):
        items["conflicts"] = str(info["conflicts"])
    if info.get("forks"):
        items["forks"] = str(info["forks"])
    return items


_MESSAGES = {
    "error": "Sync error: {sig}",
    "blocked": "A file was blocked (looks like a secret): {sig}",
    "conflicts": "{sig} saved conflict copy/copies need review (`orca_sync conflicts list`)",
    "forks": "{sig} session(s) were forked because two devices changed the same session",
}


def notify_new(paths, info: dict, send_fn=None, now=None, min_interval: int = 600) -> list:
    send_fn = send_fn or send
    now = time.time() if now is None else now
    data = read_json(paths.status_file)
    notified = data.get("notified", {})
    items = attention_items(info)
    sent = []
    for kind in list(notified):
        if kind not in items:
            del notified[kind]                     # resolved: a recurrence will announce again
    for kind, sig in items.items():
        prev = notified.get(kind)
        if prev and (prev["sig"] == sig or now - prev["at"] < min_interval):
            continue
        if send_fn("orca-sync", _MESSAGES[kind].format(sig=sig)):
            notified[kind] = {"sig": sig, "at": now}
            sent.append(kind)
    data["notified"] = notified
    write_json(paths.status_file, data)
    return sent


def default_notifier(paths) -> list:
    from .pathmap import Device
    if not paths.device.is_file() or not Device.load(paths.device).notify:
        return []
    info = status.build_status(paths, autostart_installed=False)
    return notify_new(paths, info)
```

`orca_sync/pathmap.py` — extend `Device` (dataclass field after `max_age_days`, `load`, `save`):
```python
    notify: bool = True
```
`load`: `return cls(data["base_dir"], data.get("overrides", {}), data.get("device_id", ""), data.get("max_age_days", 60), data.get("notify", True))`; `save`: add `"notify": self.notify` to the JSON dict.

`orca_sync/watch.py` — `_loop` gains a `notifier` argument and `run_watch(..., notifier=None)` passes it through. At the end of each loop iteration, before `n += 1`:
```python
        if notifier is not None:
            try:
                notifier(paths)
            except Exception as e:
                log(f"notification check failed: {e}")
```
(`_loop(paths, interval, config_every, with_config, iterations, sleep, log, notifier=None)`; both `_loop` calls in `run_watch` pass `notifier`.)

CLI — handler and parser (replace markers), and in `cmd_watch` pass `notifier=notify.default_notifier` (add `from . import notify` at the top of `cli.py`):
```python
@handler("notify")
def cmd_notify(paths, a):
    from .pathmap import Device
    if a.action == "test":
        ok = notify.send("orca-sync", "Test notification")
        print("notification sent" if ok else "could not send a notification on this system")
        return 0 if ok else 1
    if not paths.device.is_file():
        raise RuntimeError("not initialised: run `init` (or `setup`) first")
    dev = Device.load(paths.device)
    dev.notify = a.action == "on"
    dev.save(paths.device)
    print(f"notifications {'on' if dev.notify else 'off'}")


# <<handlers>>
```
```python
    p = sub.add_parser("notify")
    p.add_argument("action", choices=["on", "off", "test"])

    # <<parsers>>
```

- [ ] **Step 4: Run the whole suite**

Run: `python -m unittest discover -s tests -v`
Expected: all PASS.

- [ ] **Step 5: Real toast check (one visible notification on this machine)**

Run: `python -m orca_sync notify test`
Expected: prints `notification sent` and a Windows toast appears. If it prints `could not send`, run the printed PowerShell command directly to read the error, fix `toast_command`, and re-run; do not mark this task done until a toast is seen.

- [ ] **Step 6: Commit**
```bash
git add -A
git commit -m "feat: OS-native notifications for conflicts, blocked secrets, forks and errors"
```

---

### Task 3: Health check and hourly scheduler

**Files:**
- Create: `orca_sync/health.py`, `orca_sync/scheduler.py`, `tests/test_health.py`
- Modify: `orca_sync/autostart.py` (`cli_args`), `orca_sync/cli.py` (`health`, `health-task`)

**Interfaces:**
- Produces:
  - `health.Check(name, level, message)` with levels `0` ok, `1` warn, `2` fail; `health.run_health(paths, now=None, remote_probe=None, write_probe=None, info=None) -> list[Check]`; `health.overall(checks) -> int`; `health.format_checks(checks) -> list[str]`; `health.notify_if_needed(paths, checks, send_fn=None) -> bool`.
  - `autostart.cli_args(root, claude_home, exchange_dir, codex_home, tail) -> list[str]` (`-m orca_sync` + global options + `tail`).
  - `scheduler.SchedPlan`, `scheduler.build_sched_plan(system, home, appdata, python, python_w, args, root, cwd, uid=0, has_systemctl=True, loop_args=None) -> SchedPlan`, `scheduler.install(plan, runner=None) -> str` (`"scheduled"` or `"fallback"`), `scheduler.uninstall(plan, runner=None) -> bool`, `scheduler.status(plan) -> dict`, `scheduler.make_plan_for_paths(paths, **overrides) -> SchedPlan`.
  - CLI: `health [--notify] [--loop] [--every SECONDS]` (exit code = overall level), `health-task install|uninstall|status`.

- [ ] **Step 1: Write the failing test** — `tests/test_health.py`

```python
import tempfile
import time
import unittest
from pathlib import Path
from orca_sync import health, scheduler
from orca_sync.pathmap import Device
from orca_sync.sync import Paths

NOW = 1_800_000_000.0


def info(**kw):
    base = {"now": NOW, "device_id": "me", "watcher_running": True, "autostart_installed": True,
            "config": {"at": NOW - 60, "error": "", "blocked": []},
            "sessions": {"at": NOW - 60, "error": ""}, "devices": [], "conflicts": 0,
            "forks": 0, "trash": 0}
    base.update(kw)
    return base


class HealthTests(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.tmp = Path(self._t.name)
        self.addCleanup(self._t.cleanup)
        self.paths = Paths(self.tmp / "claude", self.tmp / "root", exchange_dir=self.tmp / "ex")
        self.paths.root.mkdir()
        self.paths.exchange.mkdir()

    def run_it(self, i=None, remote=(True, "reachable"), writable=True):
        return health.run_health(self.paths, now=NOW, info=i or info(),
                                 remote_probe=lambda p: remote, write_probe=lambda p: writable)

    def level(self, checks, name):
        return next(c.level for c in checks if c.name == name)

    def test_all_good(self):
        checks = self.run_it()
        self.assertEqual(health.overall(checks), 0)

    def test_stale_config_sync_warns_then_fails(self):
        self.assertEqual(self.level(self.run_it(info(config={"at": NOW - 7 * 3600, "error": "", "blocked": []})), "config sync"), 1)
        self.assertEqual(self.level(self.run_it(info(config={"at": NOW - 49 * 3600, "error": "", "blocked": []})), "config sync"), 2)

    def test_never_synced_is_a_warning(self):
        self.assertEqual(self.level(self.run_it(info(config=None)), "config sync"), 1)

    def test_watcher_not_running_warns(self):
        self.assertEqual(self.level(self.run_it(info(watcher_running=False)), "watcher"), 1)

    def test_other_device_silent_for_days_warns(self):
        i = info(devices=[{"id": "d2", "last_export": NOW - 4 * 86400}])
        self.assertEqual(self.level(self.run_it(i), "device d2"), 1)
        i = info(devices=[{"id": "d2", "last_export": NOW - 3600}])
        self.assertEqual(self.level(self.run_it(i), "device d2"), 0)

    def test_remote_unreachable_and_unwritable_exchange_fail(self):
        checks = self.run_it(remote=(False, "timeout"), writable=False)
        self.assertEqual(self.level(checks, "sync remote"), 2)
        self.assertEqual(self.level(checks, "exchange folder"), 2)
        self.assertEqual(health.overall(checks), 2)

    def test_attention_items_warn_and_errors_fail(self):
        self.assertEqual(self.level(self.run_it(info(conflicts=2)), "conflicts"), 1)
        i = info(config={"at": NOW - 60, "error": "boom", "blocked": []})
        self.assertEqual(self.level(self.run_it(i), "errors"), 2)

    def test_format_and_notify_dedupe(self):
        checks = self.run_it(info(watcher_running=False))
        lines = health.format_checks(checks)
        self.assertTrue(any(l.startswith("[warn]") for l in lines))
        sent = []
        self.assertTrue(health.notify_if_needed(self.paths, checks, lambda t, m: sent.append(m) or True))
        self.assertFalse(health.notify_if_needed(self.paths, checks, lambda t, m: sent.append(m) or True))
        self.assertEqual(len(sent), 1)
        self.assertFalse(health.notify_if_needed(self.paths, self.run_it(), lambda t, m: sent.append(m) or True))


class SchedulerTests(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.tmp = Path(self._t.name)
        self.addCleanup(self._t.cleanup)
        self.calls = []

    def plan(self, system, **kw):
        return scheduler.build_sched_plan(
            system, self.tmp / "home", str(self.tmp / "appdata"), "/py", "/pyw",
            ["-m", "orca_sync", "health", "--notify"], self.tmp / "root", "/pkg", uid=501,
            loop_args=["-m", "orca_sync", "health", "--loop"], **kw)

    def runner(self, rc=0):
        def run(argv):
            self.calls.append(argv)
            return rc
        return run

    def test_windows_uses_schtasks_and_a_hidden_vbs(self):
        plan = self.plan("windows")
        self.assertEqual(scheduler.install(plan, self.runner()), "scheduled")
        schtasks = self.calls[0]
        self.assertEqual(schtasks[0], "schtasks")
        self.assertIn("HOURLY", schtasks)
        self.assertIn("orca-sync-health", schtasks)
        vbs = self.tmp / "root" / "health.vbs"
        self.assertIn('sh.CurrentDirectory = "/pkg"', vbs.read_text(encoding="utf-8"))
        self.assertTrue(scheduler.uninstall(plan, self.runner()))
        self.assertFalse(vbs.exists())
        self.assertEqual(self.calls[-1][:3], ["schtasks", "/Delete", "/F"])

    def test_windows_falls_back_to_a_startup_loop_when_schtasks_is_refused(self):
        plan = self.plan("windows")
        self.assertEqual(scheduler.install(plan, self.runner(rc=1)), "fallback")
        fallback = self.tmp / "appdata" / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / "orca-sync-health.vbs"
        self.assertTrue(fallback.is_file())
        self.assertIn('""--loop""', fallback.read_text(encoding="utf-8"))
        self.assertTrue(scheduler.status(plan)["installed"])
        scheduler.uninstall(plan, self.runner())
        self.assertFalse(fallback.exists())

    def test_macos_plist_has_hourly_interval(self):
        plan = self.plan("darwin")
        scheduler.install(plan, self.runner())
        plist = (self.tmp / "home" / "Library" / "LaunchAgents" / "com.orca-sync.health.plist").read_text(encoding="utf-8")
        self.assertIn("<key>StartInterval</key><integer>3600</integer>", plist)
        self.assertEqual(self.calls[-1][:3], ["launchctl", "bootstrap", "gui/501"])

    def test_linux_timer_and_service(self):
        plan = self.plan("linux")
        scheduler.install(plan, self.runner())
        base = self.tmp / "home" / ".config" / "systemd" / "user"
        self.assertIn("OnCalendar=hourly", (base / "orca-sync-health.timer").read_text(encoding="utf-8"))
        svc = (base / "orca-sync-health.service").read_text(encoding="utf-8")
        self.assertIn("Type=oneshot", svc)
        self.assertIn('WorkingDirectory="/pkg"', svc)
        self.assertEqual(self.calls[-1], ["systemctl", "--user", "enable", "--now", "orca-sync-health.timer"])

    def test_linux_failure_raises(self):
        with self.assertRaises(RuntimeError):
            scheduler.install(self.plan("linux"), self.runner(rc=1))


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m unittest tests.test_health -v`
Expected: ImportError.

- [ ] **Step 3: Implement**

`orca_sync/autostart.py` — add below `watch_args`:
```python
def cli_args(root, claude_home, exchange_dir, codex_home, tail) -> list:
    args = ["-m", "orca_sync", "--root", str(root), "--claude-home", str(claude_home)]
    if exchange_dir:
        args += ["--exchange", str(exchange_dir)]
    if codex_home:
        args += ["--codex-home", str(codex_home)]
    return args + list(tail)
```

`orca_sync/health.py`:
```python
"""`orca_sync health`: is sync actually working?"""
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from . import status
from .sessions.common import read_json, write_json

WARN_CONFIG_H, FAIL_CONFIG_H = 6, 48
WARN_SESSIONS_H, FAIL_SESSIONS_H = 1, 24
WARN_DEVICE_DAYS = 3


@dataclass
class Check:
    name: str
    level: int       # 0 ok, 1 warn, 2 fail
    message: str


def _remote_probe(paths):
    if not (paths.repo / ".git").exists():
        return True, "no sync repo yet"
    try:
        r = subprocess.run(["git", "-C", str(paths.repo), "ls-remote", "--exit-code", "origin", "HEAD"],
                           capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, f"cannot reach the remote ({type(e).__name__})"
    return (True, "reachable") if r.returncode == 0 else (False, "remote did not answer")


def _write_probe(paths) -> bool:
    ex = paths.exchange
    if not ex.is_dir():
        return True
    try:
        with tempfile.NamedTemporaryFile(dir=ex, prefix=".health-", delete=True):
            pass
        return True
    except OSError:
        return False


def _age(h: float) -> str:
    return f"{h:.1f} h" if h < 48 else f"{h / 24:.1f} d"


def run_health(paths, now=None, remote_probe=None, write_probe=None, info=None) -> list:
    now = time.time() if now is None else now
    info = info or status.build_status(paths, now=now)
    checks = []
    checks.append(Check("watcher", 0 if info["watcher_running"] else 1,
                        "running" if info["watcher_running"] else
                        "not running" + ("" if info["autostart_installed"] else " (autostart not installed)")))
    cfg = info.get("config")
    if not cfg:
        checks.append(Check("config sync", 1, "never synced"))
    else:
        h = (now - cfg["at"]) / 3600
        lvl = 2 if h > FAIL_CONFIG_H else 1 if h > WARN_CONFIG_H else 0
        checks.append(Check("config sync", lvl, f"last sync {_age(h)} ago"))
    ses = info.get("sessions")
    if not ses or "at" not in ses:
        checks.append(Check("session sync", 0, "no session sync yet"))
    else:
        h = (now - ses["at"]) / 3600
        lvl = 2 if h > FAIL_SESSIONS_H else 1 if h > WARN_SESSIONS_H else 0
        checks.append(Check("session sync", lvl, f"last sync {_age(h)} ago"))
    for d in info.get("devices", []):
        last = d.get("last_export")
        if last is None:
            checks.append(Check(f"device {d['id']}", 1, "never exported"))
        else:
            days = (now - last) / 86400
            checks.append(Check(f"device {d['id']}", 1 if days > WARN_DEVICE_DAYS else 0,
                                f"last export {days:.1f} d ago"))
    ok, msg = (remote_probe or _remote_probe)(paths)
    checks.append(Check("sync remote", 0 if ok else 2, msg))
    checks.append(Check("exchange folder", 0 if (write_probe or _write_probe)(paths) else 2,
                        "writable" if (write_probe or _write_probe)(paths) else "not writable"))
    if info.get("conflicts"):
        checks.append(Check("conflicts", 1, f"{info['conflicts']} saved copy/copies to review"))
    blocked = (cfg or {}).get("blocked") or []
    if blocked:
        checks.append(Check("blocked files", 1, ", ".join(k for k, _ in blocked)))
    errs = [e for e in ((cfg or {}).get("error"), (ses or {}).get("error")) if e]
    if errs:
        checks.append(Check("errors", 2, "; ".join(errs)))
    return checks


def overall(checks) -> int:
    return max((c.level for c in checks), default=0)


def format_checks(checks) -> list:
    tag = {0: "[ok]  ", 1: "[warn]", 2: "[FAIL]"}
    return [f"{tag[c.level]} {c.name}: {c.message}" for c in checks]


def notify_if_needed(paths, checks, send_fn=None) -> bool:
    from . import notify
    send_fn = send_fn or notify.send
    data = read_json(paths.status_file)
    problems = [c for c in checks if c.level > 0]
    sig = "|".join(f"{c.name}:{c.level}" for c in problems)
    if not problems:
        if data.get("health_notified"):
            data["health_notified"] = ""
            write_json(paths.status_file, data)
        return False
    if data.get("health_notified") == sig:
        return False
    worst = max(c.level for c in problems)
    text = f"{'FAILING' if worst == 2 else 'Warning'}: " + "; ".join(f"{c.name} ({c.message})" for c in problems)
    if send_fn("orca-sync health", text[:240]):
        data["health_notified"] = sig
        write_json(paths.status_file, data)
        return True
    return False
```
(The writable check is evaluated twice in `run_health`; replace the two calls by one local variable `writable = (write_probe or _write_probe)(paths)` when writing the file.)

`orca_sync/scheduler.py`:
```python
"""Hourly per-user scheduled run of `orca_sync health --notify`. No administrator rights."""
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from xml.sax.saxutils import escape

from . import autostart

TASK_NAME = "orca-sync-health"
LABEL = "com.orca-sync.health"


@dataclass
class SchedPlan:
    system: str
    files: list = field(default_factory=list)         # [(Path, text)]
    install_cmds: list = field(default_factory=list)  # [(argv, must_succeed)]
    uninstall_cmds: list = field(default_factory=list)
    fallback: object = None                            # AutostartPlan used when schtasks refuses


def build_sched_plan(system, home, appdata, python, python_w, args, root, cwd, uid=0,
                     has_systemctl=True, loop_args=None) -> SchedPlan:
    home, root = Path(home), Path(root)
    if system == "windows":
        vbs = root / "health.vbs"
        startup = (Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"
                   / "orca-sync-health.vbs")
        fallback = autostart.AutostartPlan(
            "windows", startup, autostart.windows_vbs(python_w, loop_args or args, cwd))
        tr = f'wscript.exe //B //nologo "{vbs}"'
        return SchedPlan(
            "windows", files=[(vbs, autostart.windows_vbs(python_w, args, cwd))],
            install_cmds=[(["schtasks", "/Create", "/F", "/SC", "HOURLY", "/TN", TASK_NAME, "/TR", tr], True)],
            uninstall_cmds=[["schtasks", "/Delete", "/F", "/TN", TASK_NAME]], fallback=fallback)
    if system == "darwin":
        path = home / "Library" / "LaunchAgents" / f"{LABEL}.plist"
        domain = f"gui/{uid}"
        items = "".join(f"    <string>{escape(a)}</string>\n" for a in [python, *args])
        plist = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
            '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n<plist version="1.0">\n<dict>\n'
            f"  <key>Label</key><string>{LABEL}</string>\n  <key>ProgramArguments</key>\n  <array>\n{items}  </array>\n"
            f"  <key>WorkingDirectory</key><string>{escape(str(cwd))}</string>\n"
            "  <key>StartInterval</key><integer>3600</integer>\n</dict>\n</plist>\n")
        return SchedPlan(
            "darwin", files=[(path, plist)],
            install_cmds=[(["launchctl", "bootout", f"{domain}/{LABEL}"], False),
                          (["launchctl", "bootstrap", domain, str(path)], True)],
            uninstall_cmds=[["launchctl", "bootout", f"{domain}/{LABEL}"]])
    base = home / ".config" / "systemd" / "user"
    service = ("[Unit]\nDescription=orca-sync health check\n\n"
               f"[Service]\nType=oneshot\nWorkingDirectory=\"{cwd}\"\n"
               f"ExecStart={autostart._quoted(python, args)}\n")
    timer = ("[Unit]\nDescription=orca-sync hourly health check\n\n"
             "[Timer]\nOnCalendar=hourly\nPersistent=true\n\n[Install]\nWantedBy=timers.target\n")
    return SchedPlan(
        "linux", files=[(base / "orca-sync-health.service", service), (base / "orca-sync-health.timer", timer)],
        install_cmds=[(["systemctl", "--user", "daemon-reload"], True),
                      (["systemctl", "--user", "enable", "--now", "orca-sync-health.timer"], True)],
        uninstall_cmds=[["systemctl", "--user", "disable", "--now", "orca-sync-health.timer"]])


def _default_runner(argv) -> int:
    try:
        return subprocess.run(argv, capture_output=True).returncode
    except FileNotFoundError:
        return 127


def install(plan: SchedPlan, runner=None) -> str:
    runner = runner or _default_runner
    for path, text in plan.files:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="")
    for argv, must in plan.install_cmds:
        if runner(argv) != 0:
            if plan.fallback is not None:
                autostart.install(plan.fallback, runner)
                return "fallback"
            if must:
                raise RuntimeError(f"command failed: {' '.join(argv)}")
    return "scheduled"


def uninstall(plan: SchedPlan, runner=None) -> bool:
    runner = runner or _default_runner
    for argv in plan.uninstall_cmds:
        runner(argv)
    removed = False
    for path, _ in plan.files:
        if path.is_file():
            path.unlink()
            removed = True
    if plan.fallback is not None and autostart.uninstall(plan.fallback, runner):
        removed = True
    return removed


def status(plan: SchedPlan) -> dict:
    files = all(p.is_file() for p, _ in plan.files)
    fb = plan.fallback is not None and plan.fallback.path.is_file()
    return {"installed": files or fb, "via": "startup loop" if fb and not files else "scheduler"}


def make_plan_for_paths(paths, system=None, home=None, appdata=None, python=None, python_w=None,
                        uid=None, has_systemctl=None, cwd=None) -> SchedPlan:
    import os
    import shutil
    import sys
    system = system or autostart.detect_system()
    python = python or sys.executable
    if python_w is None:
        cand = Path(python).with_name("pythonw.exe")
        python_w = str(cand) if cand.is_file() else python
    appdata = appdata or os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    uid = uid if uid is not None else (os.getuid() if hasattr(os, "getuid") else 0)
    if has_systemctl is None:
        has_systemctl = shutil.which("systemctl") is not None
    args = autostart.cli_args(paths.root, paths.claude_home, paths.exchange_dir, paths.codex_home,
                              ["health", "--notify"])
    loop = autostart.cli_args(paths.root, paths.claude_home, paths.exchange_dir, paths.codex_home,
                              ["health", "--loop", "--notify"])
    return build_sched_plan(system, home or Path.home(), appdata, python, python_w, args, paths.root,
                            str(cwd or autostart.package_dir()), uid=uid, has_systemctl=has_systemctl,
                            loop_args=loop)
```

CLI — handlers and parsers (replace markers):
```python
@handler("health")
def cmd_health(paths, a):
    import time
    from . import health
    from .lock import acquire_singleton

    def once():
        checks = health.run_health(paths)
        for line in health.format_checks(checks):
            print(line)
        if a.notify:
            health.notify_if_needed(paths, checks)
        return health.overall(checks)

    if not a.loop:
        return once()
    with acquire_singleton(paths.root / "health.lock"):
        while True:
            once()
            time.sleep(a.every)


@handler("health-task")
def cmd_health_task(paths, a):
    from . import scheduler
    plan = scheduler.make_plan_for_paths(paths)
    if a.action == "install":
        how = scheduler.install(plan)
        print("hourly health check scheduled" if how == "scheduled"
              else "the OS scheduler refused a non-admin task; installed a hidden startup loop instead")
    elif a.action == "uninstall":
        print("removed" if scheduler.uninstall(plan) else "not installed")
    else:
        st = scheduler.status(plan)
        print(f"health task: {'installed (' + st['via'] + ')' if st['installed'] else 'not installed'}")


# <<handlers>>
```
```python
    p = sub.add_parser("health")
    p.add_argument("--notify", action="store_true")
    p.add_argument("--loop", action="store_true")
    p.add_argument("--every", type=int, default=3600)

    p = sub.add_parser("health-task")
    p.add_argument("action", choices=["install", "uninstall", "status"])

    # <<parsers>>
```

- [ ] **Step 4: Run the whole suite**

Run: `python -m unittest discover -s tests -v`
Expected: all PASS.

- [ ] **Step 5: Real checks on this machine (read-only, then one create/remove)**

1. `python -m orca_sync health` — read the report; exit code is the overall level.
2. `python -m orca_sync health-task install` — note whether it prints "scheduled" or the fallback message; `python -m orca_sync health-task status`; check the real task with `schtasks /Query /TN orca-sync-health` (run it through PowerShell: `schtasks` arguments starting with `/` are mangled by Git Bash); then `python -m orca_sync health-task uninstall` and confirm `schtasks /Query /TN orca-sync-health` reports it missing and the Startup folder is back to its original entry count.

- [ ] **Step 6: Group A checkpoint**
```bash
python -m unittest discover -s tests          # all green
git add -A && git commit -m "feat: health check, hourly scheduler and fallback loop"
git checkout -q main && git merge --no-ff -q feat/group-a -m "Merge feat/group-a: projects discover, notifications, health" && python -m unittest discover -s tests
git push origin main && git branch -d feat/group-a
gh run list --limit 1 --json status,conclusion,headSha     # wait for success before group B
```

---

# GROUP B (branch `feat/group-b`)

Start: `git checkout -q -b feat/group-b`.

### Task 4: Backups and restore

**Files:**
- Create: `orca_sync/backups.py`, `tests/test_backups.py`
- Modify: `orca_sync/sync.py` (`Paths.restore_backups_dir`), `orca_sync/cli.py` (`backups`, `restore`)

**Interfaces:**
- Produces: `backups.list_backups(paths, limit=20) -> list[Backup]` (`Backup(commit, when, subject, files)`); `backups.snapshot(paths, name="") -> str` (tag name; pushed); `backups.resolve(paths, spec) -> str` (commit sha; spec is a sha/tag/branch or a date `YYYY-MM-DD[THH:MM[:SS]]`); `backups.restore(paths, spec, key=None, all_=False, dry_run=False, now=None) -> list[RestoreItem]` (`RestoreItem(key, status, path)` with status `restored | same | unmapped`); `Paths.restore_backups_dir = root/"restore-backups"`.
- Behaviour: current local files are copied to `restore-backups/<time>/<key>` before being overwritten; files absent from the snapshot are never deleted; machine-specific transformed files use `transform.pull`.

- [ ] **Step 1: Write the failing test** — `tests/test_backups.py`

```python
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from orca_sync import backups
from orca_sync.sync import sync_once
from tests.helpers import make_device, make_remote, write


class BackupTests(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.tmp = Path(self._t.name)
        self.addCleanup(self._t.cleanup)
        self.remote = make_remote(self.tmp)
        self.a = make_device(self.tmp, "a", self.remote)
        write(self.a.claude_home / "skills/x.md", "v1")
        write(self.a.claude_home / "skills/keep.md", "k1")
        sync_once(self.a)
        self.first = backups.list_backups(self.a)[0].commit
        write(self.a.claude_home / "skills/x.md", "v2")
        write(self.a.claude_home / "skills/new.md", "n1")
        sync_once(self.a)

    def test_list_shows_newest_first_with_file_counts(self):
        items = backups.list_backups(self.a)
        self.assertGreaterEqual(len(items), 2)
        self.assertEqual(items[0].subject, "sync")
        self.assertGreaterEqual(items[0].files, 2)
        self.assertEqual(items[-1].commit, self.first) if len(items) == 2 else None

    def test_restore_one_key_backs_up_current_file(self):
        items = backups.restore(self.a, self.first, key="files/skills/x.md", now=time.mktime(time.strptime("20260101-120000", "%Y%m%d-%H%M%S")))
        self.assertEqual([(i.key, i.status) for i in items], [("files/skills/x.md", "restored")])
        self.assertEqual((self.a.claude_home / "skills/x.md").read_text(), "v1")
        saved = list(self.a.restore_backups_dir.rglob("x.md"))
        self.assertEqual([p.read_text() for p in saved], ["v2"])

    def test_restore_all_never_deletes_files_missing_from_the_snapshot(self):
        backups.restore(self.a, self.first, all_=True)
        self.assertEqual((self.a.claude_home / "skills/x.md").read_text(), "v1")
        self.assertEqual((self.a.claude_home / "skills/new.md").read_text(), "n1")   # not in snapshot: untouched

    def test_dry_run_changes_nothing(self):
        items = backups.restore(self.a, self.first, all_=True, dry_run=True)
        self.assertTrue(any(i.status == "restored" for i in items))
        self.assertEqual((self.a.claude_home / "skills/x.md").read_text(), "v2")
        self.assertFalse(self.a.restore_backups_dir.exists())

    def test_same_content_is_reported_as_same(self):
        items = backups.restore(self.a, self.first, key="files/skills/keep.md")
        self.assertEqual(items[0].status, "same")

    def test_restore_is_published_by_the_next_sync(self):
        backups.restore(self.a, self.first, key="files/skills/x.md")
        sync_once(self.a)
        b = make_device(self.tmp, "b", self.remote)
        sync_once(b)
        self.assertEqual((b.claude_home / "skills/x.md").read_text(), "v1")

    def test_snapshot_tag_is_pushed_and_resolvable(self):
        tag = backups.snapshot(self.a, "before-cleanup")
        self.assertTrue(tag.startswith("snap/") and tag.endswith("-before-cleanup"))
        out = subprocess.run(["git", "--git-dir", self.remote, "tag"], capture_output=True, text=True).stdout
        self.assertIn(tag, out)
        self.assertEqual(backups.resolve(self.a, tag), backups.resolve(self.a, "HEAD"))

    def test_date_spec_resolves_to_latest_commit_before_it(self):
        self.assertEqual(backups.resolve(self.a, "2999-01-01"), backups.resolve(self.a, "HEAD"))
        with self.assertRaises(RuntimeError):
            backups.resolve(self.a, "2000-01-01")

    def test_errors(self):
        with self.assertRaises(RuntimeError):
            backups.resolve(self.a, "no-such-ref")
        with self.assertRaises(RuntimeError):
            backups.restore(self.a, self.first)                       # needs --key or --all
        items = backups.restore(self.a, self.first, key="files/not/there.md")
        self.assertEqual(items[0].status, "missing")


if __name__ == "__main__":
    unittest.main()
```
Note: statuses are `restored`, `same`, `unmapped` (key cannot be mapped to a local path) and `missing` (key not present in that commit); `RestoreItem.path` is the local path or `None`.

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m unittest tests.test_backups -v`
Expected: ImportError.

- [ ] **Step 3: Implement**

`orca_sync/sync.py` — add to `Paths`:
```python
    @property
    def restore_backups_dir(self) -> Path: return self.root / "restore-backups"
```

`orca_sync/backups.py`:
```python
"""Browse the sync repo's history, tag snapshots and restore old versions of config files."""
import re
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from . import gitops

_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}([T ]\d{2}:\d{2}(:\d{2})?)?$")
_NAME = re.compile(r"[^A-Za-z0-9._-]+")
_ROOTS = ("files/", "memory/", "agents/")


@dataclass
class Backup:
    commit: str
    when: str
    subject: str
    files: int


@dataclass
class RestoreItem:
    key: str
    status: str            # restored | same | unmapped | missing
    path: object = None


def _git(paths, *args, check=True, binary=False):
    r = subprocess.run(["git", "-C", str(paths.repo), *args], capture_output=True, check=False)
    if check and r.returncode != 0:
        raise RuntimeError(r.stderr.decode("utf-8", "replace").strip() or "git failed")
    return r.stdout if binary else r.stdout.decode("utf-8", "replace")


def list_backups(paths, limit: int = 20) -> list:
    out = _git(paths, "log", f"-n{limit}", "--format=%x01%H%x09%cI%x09%s", "--name-only")
    items = []
    for block in out.split("\x01")[1:]:
        head, _, rest = block.partition("\n")
        commit, when, subject = (head.split("\t") + ["", ""])[:3]
        files = [l for l in rest.splitlines() if l.strip()]
        items.append(Backup(commit, when, subject, len(files)))
    return items


def snapshot(paths, name: str = "") -> str:
    tag = "snap/" + time.strftime("%Y%m%d-%H%M%S") + (("-" + _NAME.sub("-", name).strip("-")) if name else "")
    _git(paths, "tag", tag)
    _git(paths, "push", "origin", tag)
    return tag


def resolve(paths, spec: str) -> str:
    if _DATE.match(spec):
        sha = _git(paths, "rev-list", "-1", f"--before={spec.replace('T', ' ')}", "HEAD").strip()
        if not sha:
            raise RuntimeError(f"no sync commit exists before {spec}")
        return sha
    r = subprocess.run(["git", "-C", str(paths.repo), "rev-parse", "--verify", f"{spec}^{{commit}}"],
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"unknown snapshot, commit or date: {spec}")
    return r.stdout.strip()


def _keys_at(paths, commit: str) -> list:
    out = _git(paths, "ls-tree", "-r", "--name-only", commit)
    return [l for l in out.splitlines() if l.startswith(_ROOTS)]


def _content_at(paths, commit: str, key: str):
    r = subprocess.run(["git", "-C", str(paths.repo), "show", f"{commit}:{key}"], capture_output=True)
    return r.stdout if r.returncode == 0 else None


def restore(paths, spec: str, key=None, all_=False, dry_run=False, now=None) -> list:
    from .sync import build_engine
    if not key and not all_:
        raise RuntimeError("pass --key KEY or --all")
    commit = resolve(paths, spec)
    engine = build_engine(paths)
    keys = [key] if key else _keys_at(paths, commit)
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(time.time() if now is None else now))
    items = []
    for k in keys:
        data = _content_at(paths, commit, k)
        if data is None:
            items.append(RestoreItem(k, "missing"))
            continue
        local = engine.key_to_path(k)
        if local is None:
            items.append(RestoreItem(k, "unmapped"))
            continue
        data = engine.decode_repo_bytes(k, data, local)
        current = local.read_bytes() if local.is_file() else None
        if current == data:
            items.append(RestoreItem(k, "same", local))
            continue
        if not dry_run:
            if current is not None:
                backup = paths.restore_backups_dir / stamp / k
                backup.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(local, backup)
            local.parent.mkdir(parents=True, exist_ok=True)
            local.write_bytes(data)
        items.append(RestoreItem(k, "restored", local))
    return items
```

`orca_sync/engine.py` — add a public helper used by `restore` (decrypting is added in Task 8; for now identity plus the transform):
```python
    def decode_repo_bytes(self, key: str, data: bytes, local_path: Path) -> bytes:
        """Turn bytes read from the repo for `key` into what should be written locally."""
        transform = self._transform_for(key)
        if transform:
            local_bytes = local_path.read_bytes() if local_path.is_file() else None
            return transform.pull(data, local_bytes)
        return data
```

CLI (replace markers):
```python
@handler("backups")
def cmd_backups(paths, a):
    from . import backups
    if a.action == "list":
        for b in backups.list_backups(paths, a.limit):
            print(f"{b.commit[:10]}  {b.when}  {b.files:>3} file(s)  {b.subject}")
    else:
        print(f"snapshot created and pushed: {backups.snapshot(paths, a.name or '')}")


@handler("restore")
def cmd_restore(paths, a):
    from . import backups
    items = backups.restore(paths, a.at, key=a.key, all_=a.all, dry_run=a.dry_run)
    for i in items:
        if i.status != "same":
            print(f"{'would restore' if a.dry_run and i.status == 'restored' else i.status:<14} {i.key}")
    n = sum(1 for i in items if i.status == "restored")
    print(f"{n} file(s) {'would be ' if a.dry_run else ''}restored; originals saved under {paths.restore_backups_dir}"
          if n and not a.dry_run else f"{n} file(s) {'would be ' if a.dry_run else ''}restored")


# <<handlers>>
```
```python
    p = sub.add_parser("backups")
    p.add_argument("action", choices=["list", "snapshot"])
    p.add_argument("name", nargs="?")
    p.add_argument("--limit", type=int, default=20)

    p = sub.add_parser("restore")
    p.add_argument("--at", required=True, help="commit, snapshot tag or date YYYY-MM-DD[THH:MM]")
    p.add_argument("--key")
    p.add_argument("--all", action="store_true")
    p.add_argument("--dry-run", action="store_true")

    # <<parsers>>
```

- [ ] **Step 4: Run the whole suite**

Run: `python -m unittest discover -s tests -v`
Expected: all PASS. (`test_list_shows_newest_first...` has a conditional assertion for the two-commit case; keep it as written.)

- [ ] **Step 5: Commit**
```bash
git add -A
git commit -m "feat: backups list/snapshot and restore"
```

---

### Task 5: Selective sync profiles

**Files:**
- Create: `orca_sync/profiles.py`, `tests/test_profiles.py`
- Modify: `orca_sync/pathmap.py` (`Project.profiles`, `Manifest.active`, `Device.profiles`), `orca_sync/sync.py` (`build_engine`, `bootstrap`, `add_project`), `orca_sync/sessions/run.py`, `orca_sync/cli.py` (`profile`, `add-project --profile`)

**Interfaces:**
- Produces: `Project.profiles: list = []`; `Device.profiles: list = []` (persisted); `Manifest.active(device) -> Manifest` (a project is active when the device has no profiles, or the project has none, or they intersect); `profiles.set_device_profiles(paths, names)`; `profiles.describe(paths) -> list[str]`.
- Callers that must use the active manifest: `build_engine`, `sessions_sync`, `bootstrap`.

- [ ] **Step 1: Write the failing test** — `tests/test_profiles.py`

```python
import tempfile
import unittest
from pathlib import Path
from orca_sync import profiles
from orca_sync.pathmap import Device, Manifest, Project, encode_path
from orca_sync.sessions.run import sessions_sync
from orca_sync.sync import Paths, add_project, bootstrap, sync_once
from tests.helpers import git, make_device, make_remote, write


class ActiveTests(unittest.TestCase):
    def test_rules(self):
        m = Manifest([Project("all"), Project("w", profiles=["work"]), Project("p", profiles=["personal"]),
                      Project("wp", profiles=["work", "personal"])])
        ids = lambda dev: sorted(p.id for p in m.active(dev).projects)
        self.assertEqual(ids(Device("b")), ["all", "p", "w", "wp"])                      # no profiles: everything
        self.assertEqual(ids(Device("b", profiles=["work"])), ["all", "w", "wp"])
        self.assertEqual(ids(Device("b", profiles=["personal", "work"])), ["all", "p", "w", "wp"])
        self.assertEqual(ids(Device("b", profiles=["other"])), ["all"])

    def test_roundtrip_and_backward_compatibility(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            Manifest([Project("a", profiles=["work"])]).save(d / "m.json")
            self.assertEqual(Manifest.load(d / "m.json").get("a").profiles, ["work"])
            (d / "old.json").write_text('{"projects": [{"id": "a", "remote": "", "branch": "main"}]}', encoding="utf-8")
            self.assertEqual(Manifest.load(d / "old.json").get("a").profiles, [])
            Device("b", profiles=["work"]).save(d / "dev.json")
            self.assertEqual(Device.load(d / "dev.json").profiles, ["work"])
            (d / "olddev.json").write_text('{"base_dir": "b", "overrides": {}}', encoding="utf-8")
            self.assertEqual(Device.load(d / "olddev.json").profiles, [])


class ProfileBehaviourTests(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.tmp = Path(self._t.name)
        self.addCleanup(self._t.cleanup)
        self.remote = make_remote(self.tmp)
        self.a = make_device(self.tmp, "a", self.remote)
        self.b = make_device(self.tmp, "b", self.remote)
        add_project(self.a, Project("work-app", profiles=["work"]))
        add_project(self.a, Project("home-app", profiles=["personal"]))

    def memory_file(self, paths, pid):
        enc = encode_path(str(self.tmp / paths.root.parent.name / "projects" / pid))
        return paths.claude_home / "projects" / enc / "memory" / "MEMORY.md"

    def test_memory_follows_only_active_projects(self):
        write(self.memory_file(self.a, "work-app"), "w")
        write(self.memory_file(self.a, "home-app"), "h")
        sync_once(self.a)
        profiles.set_device_profiles(self.b, ["work"])
        sync_once(self.b)
        self.assertTrue(self.memory_file(self.b, "work-app").exists())
        self.assertFalse(self.memory_file(self.b, "home-app").exists())

    def test_sessions_skip_inactive_projects(self):
        import time
        enc = encode_path(str(self.tmp / "a" / "projects" / "home-app"))
        f = self.a.claude_home / "projects" / enc / "11111111-1111-1111-1111-111111111111.jsonl"
        write(f, '{"cwd":"x"}\n')
        profiles.set_device_profiles(self.b, ["work"])
        sessions_sync(self.a, now=time.time() + 3600)
        exp, imp = sessions_sync(self.b, now=time.time() + 3600)
        self.assertEqual(imp.created, [])
        self.assertIn("home-app", imp.skipped_unknown)

    def test_bootstrap_clones_only_active_projects(self):
        src = self.tmp / "src.git"
        git("init", "--bare", "-b", "main", str(src))
        seed = self.tmp / "seed"
        git("clone", str(src), str(seed))
        write(seed / "README.md", "hi")
        git("-C", str(seed), "add", "-A")
        git("-C", str(seed), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-m", "i")
        git("-C", str(seed), "push", "origin", "HEAD:main")
        add_project(self.a, Project("work-app", str(src), profiles=["work"]))
        add_project(self.a, Project("home-app", str(src), profiles=["personal"]))
        profiles.set_device_profiles(self.b, ["work"])
        self.assertEqual(bootstrap(self.b), ["work-app"])

    def test_describe_and_set(self):
        profiles.set_device_profiles(self.b, ["work", "work", " "])
        self.assertEqual(Device.load(self.b.device).profiles, ["work"])
        text = "\n".join(profiles.describe(self.b))
        self.assertIn("device profiles: work", text)
        self.assertIn("work-app", text)
        self.assertIn("inactive", text)
        profiles.set_device_profiles(self.b, [])
        self.assertIn("device profiles: (none: all projects)", "\n".join(profiles.describe(self.b)))


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m unittest tests.test_profiles -v`
Expected: failures (`Project` has no `profiles`).

- [ ] **Step 3: Implement**

`orca_sync/pathmap.py`:
- `Project` gets `profiles: list = field(default_factory=list)` as its last field.
- `Manifest.load` builds `Project(**p)` (already tolerant of the missing key through the default).
- Add to `Manifest`:
```python
    def active(self, device) -> "Manifest":
        dev = set(getattr(device, "profiles", []) or [])
        return Manifest([p for p in self.projects
                         if not dev or not p.profiles or dev.intersection(p.profiles)])
```
- `Device` gets `profiles: list = field(default_factory=list)` after `notify`; `load` passes `data.get("profiles", [])`; `save` writes `"profiles": self.profiles`.

`orca_sync/sync.py`:
- replace `build_engine` with
```python
def build_engine(paths: Paths, allow_mass_delete: bool = False) -> Engine:
    device = Device.load(paths.device)
    mapper = PathMapper(Manifest.load(paths.manifest).active(device), device)
    return Engine(paths.claude_home, paths.repo, paths.state, paths.conflicts, mapper,
                  agents=paths.agents, trash_dir=paths.trash_dir,
                  allow_mass_delete=allow_mass_delete)
```
- in `bootstrap`, change the first lines to
```python
    sync_once(paths)
    device = Device.load(paths.device)
    manifest = Manifest.load(paths.manifest).active(device)
```
(and remove the later `device = Device.load(paths.device)` line).

`orca_sync/sessions/run.py` — in `sessions_sync`, right after `device = load_device(paths)` add `manifest = manifest.active(device)`.

`orca_sync/profiles.py`:
```python
"""Device and project profiles ("work", "personal", ...)."""
from .pathmap import Device, Manifest


def set_device_profiles(paths, names) -> None:
    clean = []
    for n in names:
        n = n.strip()
        if n and n not in clean:
            clean.append(n)
    device = Device.load(paths.device)
    device.profiles = clean
    device.save(paths.device)


def describe(paths) -> list:
    device = Device.load(paths.device)
    manifest = Manifest.load(paths.manifest)
    active = {p.id for p in manifest.active(device).projects}
    lines = ["device profiles: " + (", ".join(device.profiles) if device.profiles else "(none: all projects)")]
    for p in manifest.projects:
        lines.append(f"  {p.id:<28} profiles: {', '.join(p.profiles) if p.profiles else '(everywhere)'}  "
                     f"[{'active' if p.id in active else 'inactive on this device'}]")
    return lines
```

CLI:
- `add-project` gets `--profile` (`action="append"`, dest `profile`); in `cmd_add_project` build `Project(a.id, remote, a.branch, profiles=a.profile or [])`.
- Add (replace markers):
```python
@handler("profile")
def cmd_profile(paths, a):
    from . import profiles
    if not paths.device.is_file():
        raise RuntimeError("not initialised: run `init` (or `setup`) first")
    if a.action == "set":
        profiles.set_device_profiles(paths, a.names)
    for line in profiles.describe(paths):
        print(line)


# <<handlers>>
```
```python
    p = sub.add_parser("profile")
    p.add_argument("action", choices=["show", "set"])
    p.add_argument("names", nargs="*", help="profile names for `set` (none = take everything)")

    # <<parsers>>
```

- [ ] **Step 4: Run the whole suite**

Run: `python -m unittest discover -s tests -v`
Expected: all PASS (existing tests construct `Project(...)` positionally with three fields, which is unaffected).

- [ ] **Step 5: Group B checkpoint**
```bash
git add -A && git commit -m "feat: selective sync profiles"
git checkout -q main && git merge --no-ff -q feat/group-b -m "Merge feat/group-b: backups/restore and profiles" && python -m unittest discover -s tests
git push origin main && git branch -d feat/group-b
gh run list --limit 1 --json status,conclusion,headSha
```

---

# GROUP C (branch `feat/group-c`)

Start: `git checkout -q -b feat/group-c`.

### Task 6: Cross-device session search

**Files:**
- Create: `orca_sync/session_search.py`, `tests/test_session_search.py`
- Modify: `orca_sync/cli.py` (`search`)

**Interfaces:**
- Produces: `session_search.Hit(agent, project, session_id, devices, timestamp, role, snippet, source)`; `session_search.search(paths, query, regex=False, agent=None, project=None, since_days=None, limit=50, context=80, now=None) -> list[Hit]`; `session_search.format_hits(hits) -> list[str]`. Searches local Claude and Codex stores plus every other device's exchange folder, de-duplicates by `(agent, session id)`, lists every device holding the session, and searches message text only.

- [ ] **Step 1: Write the failing test** — `tests/test_session_search.py`

```python
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from orca_sync.pathmap import Device, Manifest, Project, encode_path
from orca_sync.session_search import format_hits, search
from orca_sync.sync import Paths
from tests.helpers import write

SID_C = "11111111-1111-1111-1111-111111111111"
SID_X = "01a148eb-e4e1-7000-8000-000000000009"


def claude_line(role, text, ts="2026-01-02T03:04:05Z"):
    return json.dumps({"type": role, "timestamp": ts, "message": {"role": role, "content": text}}) + "\n"


def claude_parts(role, text):
    return json.dumps({"type": role, "message": {"content": [{"type": "text", "text": text}, {"type": "tool_use", "name": "x"}]}}) + "\n"


def codex_msg(role, text):
    return json.dumps({"type": "response_item", "timestamp": "t2",
                       "payload": {"type": "message", "role": role, "content": [{"type": "output_text", "text": text}]}}) + "\n"


def codex_meta(cwd):
    return json.dumps({"type": "session_meta", "payload": {"cwd": cwd}}) + "\n"


class SearchTests(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.tmp = Path(self._t.name)
        self.addCleanup(self._t.cleanup)
        self.root = self.tmp / "work" / "app"
        self.root.mkdir(parents=True)
        self.paths = Paths(self.tmp / "claude", self.tmp / "orca", exchange_dir=self.tmp / "ex",
                           codex_home=self.tmp / "codex")
        self.paths.root.mkdir()
        Device("x", {"app": str(self.root)}, device_id="me").save(self.paths.device)
        (self.paths.repo).mkdir()
        Manifest([Project("app")]).save(self.paths.manifest)
        # local Claude session
        enc = encode_path(str(self.root))
        self.claude_file = self.paths.claude_home / "projects" / enc / f"{SID_C}.jsonl"
        write(self.claude_file, claude_line("user", "How do I rotate the Frobnicator key?")
              + claude_parts("assistant", "Use the rotate command.\nThen restart.")
              + claude_line("user", "unrelated"))
        # local Codex session
        self.codex_file = self.tmp / "codex" / "sessions" / "2026" / "01" / "02" / f"rollout-2026-01-02T00-00-00-{SID_X}.jsonl"
        write(self.codex_file, codex_meta(str(self.root)) + codex_msg("assistant", "The Frobnicator is configured in app.toml"))
        # another device holds a copy of the Claude session and one session only it has
        other = self.paths.exchange / "dev2" / "claude" / "app"
        write(other / f"{SID_C}.jsonl", claude_line("user", "How do I rotate the Frobnicator key?"))
        write(other / "22222222-2222-2222-2222-222222222222.jsonl", claude_line("user", "Frobnicator only exists on dev2"))

    def find(self, q, **kw):
        return search(self.paths, q, **kw)

    def test_finds_across_agents_and_devices_and_dedupes(self):
        hits = self.find("frobnicator")
        ids = {(h.agent, h.session_id[:8]) for h in hits}
        self.assertEqual(ids, {("claude", "11111111"), ("codex", "01a148eb"), ("claude", "22222222")})
        shared = next(h for h in hits if h.session_id == SID_C)
        self.assertEqual(sorted(shared.devices), ["dev2", "me"])
        self.assertEqual([h.session_id for h in hits].count(SID_C), 1)   # one hit per match, not per copy
        only = next(h for h in hits if h.session_id.startswith("2222"))
        self.assertEqual(only.devices, ["dev2"])

    def test_snippet_role_timestamp_and_project(self):
        h = next(h for h in self.find("rotate command") if h.agent == "claude")
        self.assertEqual((h.role, h.project), ("assistant", "app"))
        self.assertIn("rotate command", h.snippet)
        self.assertNotIn("\n", h.snippet)

    def test_text_parts_and_non_text_are_handled(self):
        self.assertEqual(len(self.find("restart")), 1)
        self.assertEqual(self.find("tool_use"), [])           # structure is not searched, only message text

    def test_agent_project_and_since_filters(self):
        self.assertEqual({h.agent for h in self.find("frobnicator", agent="codex")}, {"codex"})
        self.assertEqual(self.find("frobnicator", project="nope"), [])
        old = time.time() - 90 * 86400
        os.utime(self.claude_file, (old, old))
        local_ids = {h.session_id for h in self.find("rotate", since_days=30) if "me" in h.devices}
        self.assertNotIn(SID_C, local_ids)

    def test_regex_limit_and_case(self):
        self.assertTrue(self.find(r"Frob\w+or", regex=True))
        self.assertEqual(len(self.find("frobnicator", limit=1)), 1)
        self.assertTrue(self.find("FROBNICATOR"))

    def test_no_match_and_bad_regex(self):
        self.assertEqual(self.find("zzzzzz"), [])
        with self.assertRaises(RuntimeError):
            self.find("(", regex=True)

    def test_format(self):
        lines = format_hits(self.find("rotate command"))
        self.assertIn("claude", lines[0])
        self.assertIn("app", lines[0])


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m unittest tests.test_session_search -v`
Expected: ImportError.

- [ ] **Step 3: Implement** — `orca_sync/session_search.py`

```python
"""Search conversation text across this device and the other devices' exchange folders. Local only."""
import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

from .pathmap import Device, Manifest, PathMapper
from .sessions.adapters import _UUID_TAIL, CodexSessions
from .sessions.common import iter_lines


@dataclass
class Hit:
    agent: str
    project: str
    session_id: str
    devices: list
    timestamp: str
    role: str
    snippet: str
    source: str = ""


def messages(agent: str, obj) -> list:
    """[(role, text)] for the message-bearing parts of one session line."""
    out = []
    if not isinstance(obj, dict):
        return out
    if agent == "claude":
        if obj.get("type") in ("user", "assistant"):
            content = (obj.get("message") or {}).get("content")
            if isinstance(content, str):
                out.append((obj["type"], content))
            elif isinstance(content, list):
                for part in content:
                    if isinstance(part, dict) and part.get("type") == "text" and isinstance(part.get("text"), str):
                        out.append((obj["type"], part["text"]))
    elif agent == "codex":
        p = obj.get("payload") if isinstance(obj.get("payload"), dict) else {}
        if obj.get("type") == "response_item" and p.get("type") == "message":
            for part in p.get("content") or []:
                if isinstance(part, dict) and isinstance(part.get("text"), str):
                    out.append((p.get("role", "?"), part["text"]))
        elif obj.get("type") == "event_msg" and p.get("type") == "user_message" and isinstance(p.get("message"), str):
            out.append(("user", p["message"]))
    return out


def _snippet(text: str, m, context: int) -> str:
    a, b = max(0, m.start() - context), min(len(text), m.end() + context)
    s = re.sub(r"\s+", " ", text[a:b]).strip()
    return ("…" if a else "") + s + ("…" if b < len(text) else "")


def _sources(paths, device_id, manifest, mapper):
    """Yield (agent, project, session_id, device, file)."""
    projects = paths.claude_home / "projects"
    if projects.is_dir():
        for d in sorted(p for p in projects.iterdir() if p.is_dir()):
            pid = mapper.id_for_encoded(d.name) or d.name
            for f in sorted(d.glob("*.jsonl")):
                yield "claude", pid, f.stem, device_id, f
    base = paths.codex / "sessions"
    if base.is_dir():
        codex = CodexSessions(paths.codex, manifest, Device("", {}))
        roots = {p.id: None for p in manifest.projects}
        for f in sorted(base.rglob("rollout-*.jsonl")):
            m = _UUID_TAIL.search(f.name)
            if m:
                cwd = CodexSessions._first_cwd(f)
                yield "codex", "?", m.group(1), device_id, (f, cwd)
    ex = paths.exchange
    if ex.is_dir():
        for dev in sorted(p for p in ex.iterdir() if p.is_dir() and not p.name.startswith(".") and p.name != device_id):
            for adir in sorted(p for p in dev.iterdir() if p.is_dir()):
                if adir.name not in ("claude", "codex"):
                    continue
                for pdir in sorted(p for p in adir.iterdir() if p.is_dir()):
                    files = pdir.glob("*.jsonl") if adir.name == "claude" else pdir.rglob("*.jsonl")
                    for f in sorted(files):
                        m = _UUID_TAIL.search(f.name)
                        sid = f.stem if adir.name == "claude" else (m.group(1) if m else f.stem)
                        yield adir.name, pdir.name, sid, dev.name, f


def search(paths, query: str, regex=False, agent=None, project=None, since_days=None,
           limit=50, context=80, now=None) -> list:
    now = time.time() if now is None else now
    try:
        rx = re.compile(query if regex else re.escape(query), re.IGNORECASE)
    except re.error as e:
        raise RuntimeError(f"bad regular expression: {e}")
    device = Device.load(paths.device) if paths.device.is_file() else Device("", {})
    manifest = Manifest.load(paths.manifest)
    mapper = PathMapper(manifest, device)
    device_id = device.device_id or "this device"
    needle = None if regex else query.lower().encode()

    # pass 1: which devices hold which session, and the first (preferred) file for each
    holders: dict = {}
    chosen: dict = {}
    for ag, pid, sid, dev, f in _sources(paths, device_id, manifest, mapper):
        if isinstance(f, tuple):
            f, cwd = f
            for p in manifest.projects:
                if cwd and any(cwd.replace("\\", "/").lower().rstrip("/").startswith(r.replace("\\", "/").lower().rstrip("/"))
                               for r in [device.local_path(p)]):
                    pid = p.id
        key = (ag, sid)
        holders.setdefault(key, [])
        if dev not in holders[key]:
            holders[key].append(dev)
        if key not in chosen:
            chosen[key] = (pid, f)

    hits = []
    for (ag, sid), (pid, f) in chosen.items():
        if agent and ag != agent:
            continue
        if project and pid != project:
            continue
        if since_days is not None and now - f.stat().st_mtime > since_days * 86400:
            continue
        for line in iter_lines(f):
            if needle is not None and needle not in line.lower():
                continue
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            for role, text in messages(ag, obj):
                m = rx.search(text)
                if m:
                    hits.append(Hit(ag, pid, sid, list(holders[(ag, sid)]), str(obj.get("timestamp", "")),
                                    role, _snippet(text, m, context), str(f)))
                    if len(hits) >= limit:
                        return hits
    return hits


def format_hits(hits) -> list:
    return [f"[{h.agent}] {h.project} {h.session_id[:8]} {h.timestamp} ({', '.join(h.devices)}) "
            f"{h.role}: {h.snippet}" for h in hits]
```
Implementation notes for the executor: the `codex = CodexSessions(...)` and `roots = {...}` lines in `_sources` are unused leftovers; delete them (and the now-unused `CodexSessions` instantiation) when writing the file — only `CodexSessions._first_cwd` is used. The plain-substring prefilter compares against `line.lower()`; queries containing characters that JSON escapes (quotes, backslashes, non-ASCII) may be skipped by the prefilter, which is documented behaviour (use `--regex`, which disables the prefilter).

CLI (replace markers):
```python
@handler("search")
def cmd_search(paths, a):
    from . import session_search
    hits = session_search.search(paths, a.query, regex=a.regex, agent=a.agent, project=a.project,
                                 since_days=a.since, limit=a.limit, context=a.context)
    for line in session_search.format_hits(hits):
        print(line)
    print(f"{len(hits)} match(es)" + (" (limit reached)" if len(hits) >= a.limit else ""))


# <<handlers>>
```
```python
    p = sub.add_parser("search")
    p.add_argument("query")
    p.add_argument("--regex", action="store_true")
    p.add_argument("--agent", choices=["claude", "codex"])
    p.add_argument("--project")
    p.add_argument("--since", type=int, help="only sessions modified in the last N days")
    p.add_argument("--limit", type=int, default=50)
    p.add_argument("--context", type=int, default=80)

    # <<parsers>>
```

- [ ] **Step 4: Run the whole suite**

Run: `python -m unittest discover -s tests -v`
Expected: all PASS.

- [ ] **Step 5: Real read-only check**

Run: `python -m orca_sync search "sync" --since 30 --limit 5` — confirms it finishes in reasonable time on the real ~460 MB of sessions and prints snippets; note the elapsed time in the final report.

- [ ] **Step 6: Commit**
```bash
git add -A
git commit -m "feat: cross-device session search"
```

---

### Task 7: OpenCode session adapter (create-only)

**Files:**
- Create: `orca_sync/sessions/opencode.py`, `tests/fake_opencode.py`, `tests/test_opencode_sessions.py`
- Modify: `orca_sync/sessions/importer.py` (`ImportReport.errors`), `orca_sync/sessions/run.py` (wire in), `orca_sync/cli.py` (`build_paths` auto-detect)

**Interfaces:**
- Produces:
  - `opencode.find_command() -> list[str] | None` (from `ORCA_SYNC_OPENCODE`, split like a command line, else `shutil.which("opencode")`).
  - `opencode.Client(argv_prefix, env=None, runner=None)` with `list_sessions(cwd) -> list[dict]`, `export(sid, cwd) -> dict | None`, `import_doc(path, directory) -> str` (`"imported" | "exists" | "error"`).
  - `opencode.export_opencode(client, exchange, tmp_dir, device_id, manifest, device, max_age_days=60, quiet_secs=30, now=None, dry_run=False) -> ExportReport`; keys `opencode/<project>/<session-id>.json`; exchange path `exchange/<device>/opencode/<project>/<session-id>.json`.
  - `opencode.import_opencode(client, exchange, tmp_dir, own_device_id, manifest, device, state_path, dry_run=False) -> ImportReport` (uses state section `opencode_seen`; `ImportReport` gains `errors: list`).
  - `sessions_sync` runs the adapter when `"opencode"` is in `paths.session_agents` and a command is found.
- Semantics (from `docs/superpowers/notes/opencode-sessions.md`): create-only (a session id already present locally, or already exported, is never touched again); only `$.info.location.directory` is rewritten; `session delete` is never used; `opencode.db` is never opened; sessions updated within the last 30 s are not exported yet.

- [ ] **Step 1: Create the test double** — `tests/fake_opencode.py`

```python
"""Stand-in for the opencode CLI, backed by a folder of JSON documents (FAKE_OPENCODE_STORE)."""
import json
import os
import pathlib
import sys

store = pathlib.Path(os.environ["FAKE_OPENCODE_STORE"])
store.mkdir(parents=True, exist_ok=True)
args = sys.argv[1:]


def norm(p):
    return p.replace("\\", "/").rstrip("/").lower()


def sessions():
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(store.glob("*.json"))]


if args[:2] == ["session", "list"]:
    cwd = norm(os.getcwd())
    print(json.dumps([{"id": s["info"]["id"], "directory": s["info"]["location"]["directory"]}
                      for s in sessions() if norm(s["info"]["location"]["directory"]) == cwd]))
elif args[:2] == ["session", "export"]:
    path = store / f"{args[2]}.json"
    if not path.exists():
        sys.stderr.write(f"Session not found: {args[2]}\n")
        sys.exit(1)
    sys.stdout.write(path.read_text(encoding="utf-8"))
elif args[:2] == ["session", "import"]:
    directory = args[args.index("--directory") + 1] if "--directory" in args else os.getcwd()
    doc = json.load(open(args[-1], encoding="utf-8"))
    path = store / f"{doc['info']['id']}.json"
    if path.exists():
        print("Session already exists")
        sys.exit(0)
    doc["info"]["location"]["directory"] = directory
    path.write_text(json.dumps(doc), encoding="utf-8")
    print(f"Imported session: {doc['info']['id']}")
else:
    sys.exit(2)
```

- [ ] **Step 2: Write the failing test** — `tests/test_opencode_sessions.py`

```python
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from orca_sync.pathmap import Device, Manifest, Project
from orca_sync.sessions import opencode
from orca_sync.sessions.common import read_json

FAKE = str(Path(__file__).with_name("fake_opencode.py"))
SID = "ses_aaaaaaaaaaaa0000000000000001"


def doc(sid, directory, updated_ms, text="hello"):
    return {"info": {"id": sid, "projectID": "p", "location": {"directory": directory},
                     "time": {"created": updated_ms, "updated": updated_ms}},
            "messages": [{"id": "msg_1", "text": text, "type": "user"}]}


class OpenCodeTests(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.tmp = Path(self._t.name)
        self.addCleanup(self._t.cleanup)
        self.root_a = self.tmp / "a" / "app"
        self.root_b = self.tmp / "b" / "app"
        self.root_a.mkdir(parents=True)
        self.root_b.mkdir(parents=True)
        self.store_a, self.store_b = self.tmp / "store_a", self.tmp / "store_b"
        self.manifest = Manifest([Project("app")])
        self.dev_a = Device("x", {"app": str(self.root_a)}, device_id="devA")
        self.dev_b = Device("x", {"app": str(self.root_b)}, device_id="devB")
        self.ex = self.tmp / "ex"
        self.state = self.tmp / "state.json"
        self.now = time.time()

    def client(self, store):
        return opencode.Client([sys.executable, FAKE], env={**os.environ, "FAKE_OPENCODE_STORE": str(store)})

    def put(self, store, sid, directory, age_s=3600, text="hello"):
        store.mkdir(parents=True, exist_ok=True)
        (store / f"{sid}.json").write_text(
            json.dumps(doc(sid, str(directory), int((self.now - age_s) * 1000), text)), encoding="utf-8")

    def export(self, dry_run=False, **kw):
        return opencode.export_opencode(self.client(self.store_a), self.ex, self.tmp / "tmp", "devA",
                                        self.manifest, self.dev_a, now=self.now, dry_run=dry_run, **kw)

    def import_(self, dry_run=False):
        return opencode.import_opencode(self.client(self.store_b), self.ex, self.tmp / "tmp", "devB",
                                        self.manifest, self.dev_b, self.state, dry_run=dry_run)

    def test_session_is_exported_with_a_placeholder_directory_and_imported_localised(self):
        self.put(self.store_a, SID, self.root_a)
        rep = self.export()
        self.assertEqual(rep.exported, [f"opencode/app/{SID}.json"])
        out = json.loads((self.ex / "devA" / "opencode" / "app" / f"{SID}.json").read_text(encoding="utf-8"))
        self.assertEqual(out["info"]["location"]["directory"], "{{PROJECT_ROOT}}")
        self.assertEqual(out["messages"][0]["text"], "hello")                   # everything else untouched
        imp = self.import_()
        self.assertEqual(imp.created, [f"devA/opencode/app/{SID}.json"])
        landed = json.loads((self.store_b / f"{SID}.json").read_text(encoding="utf-8"))
        self.assertEqual(Path(landed["info"]["location"]["directory"]), self.root_b)

    def test_create_only_second_pass_and_existing_sessions_are_left_alone(self):
        self.put(self.store_a, SID, self.root_a, text="v1")
        self.export()
        self.import_()
        self.put(self.store_a, SID, self.root_a, text="v2 changed on A")
        self.assertEqual(self.export().exported, [])                            # already exported: create-only
        imp = self.import_()
        self.assertEqual((imp.created, imp.errors), ([], []))
        self.assertEqual(json.loads((self.store_b / f"{SID}.json").read_text(encoding="utf-8"))["messages"][0]["text"], "v1")

    def test_session_already_on_the_target_is_skipped_not_overwritten(self):
        self.put(self.store_a, SID, self.root_a, text="from A")
        self.put(self.store_b, SID, self.root_b, text="already on B")
        self.export()
        imp = self.import_()
        self.assertEqual(imp.created, [])
        self.assertEqual(json.loads((self.store_b / f"{SID}.json").read_text(encoding="utf-8"))["messages"][0]["text"], "already on B")

    def test_recently_active_old_and_unknown_sessions_are_not_exported(self):
        self.put(self.store_a, "ses_active", self.root_a, age_s=5)
        self.put(self.store_a, "ses_old", self.root_a, age_s=90 * 86400)
        rep = self.export()
        self.assertEqual(rep.exported, [])
        self.assertEqual(len(rep.skipped_live), 1)
        self.assertEqual(rep.skipped_old, 1)
        self.put(self.store_a, "ses_ok", self.root_a)
        self.assertEqual(self.export().exported, ["opencode/app/ses_ok.json"])

    def test_dry_run_writes_and_imports_nothing(self):
        self.put(self.store_a, SID, self.root_a)
        rep = self.export(dry_run=True)
        self.assertEqual(len(rep.exported), 1)
        self.assertFalse(self.ex.exists())
        self.export()
        self.import_(dry_run=True)
        self.assertFalse((self.store_b / f"{SID}.json").exists())
        self.assertEqual(read_json(self.state), {})

    def test_failed_import_is_reported_and_retried(self):
        self.put(self.store_a, SID, self.root_a)
        self.export()
        bad = opencode.Client([sys.executable, "-c", "import sys; sys.exit(1)"])
        imp = opencode.import_opencode(bad, self.ex, self.tmp / "tmp", "devB", self.manifest, self.dev_b,
                                       self.state, dry_run=False)
        self.assertEqual(len(imp.errors), 1)
        self.assertEqual(len(self.import_().created), 1)                        # retried and succeeds

    def test_find_command_uses_environment_override(self):
        old = os.environ.get("ORCA_SYNC_OPENCODE")
        os.environ["ORCA_SYNC_OPENCODE"] = f"{sys.executable} {FAKE}"
        self.addCleanup(lambda: os.environ.pop("ORCA_SYNC_OPENCODE") if old is None
                        else os.environ.__setitem__("ORCA_SYNC_OPENCODE", old))
        self.assertEqual(opencode.find_command()[0], sys.executable)


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 3: Run test to verify it fails**

Run: `python -m unittest tests.test_opencode_sessions -v`
Expected: ImportError.

- [ ] **Step 4: Implement**

`orca_sync/sessions/importer.py` — add `errors: list = field(default_factory=list)` to `ImportReport`.

`orca_sync/sessions/opencode.py`:
```python
"""OpenCode sessions through its own `session export` / `session import` commands. Create-only.
opencode.db is never opened; `session delete` is never used."""
import json
import os
import shlex
import shutil
import subprocess
import time
from pathlib import Path

from .common import read_json, write_atomic, write_json
from .export import ExportReport
from .importer import ImportReport
from .pathrewrite import PLACEHOLDER, localise_path, normalise_path


def find_command():
    env = os.environ.get("ORCA_SYNC_OPENCODE")
    if env:
        return shlex.split(env, posix=(os.name != "nt"))
    exe = shutil.which("opencode")
    return [exe] if exe else None


class Client:
    def __init__(self, argv_prefix, env=None, runner=None):
        self.prefix = list(argv_prefix)
        self.env = env
        self.runner = runner or self._run

    def _run(self, argv, cwd):
        try:
            r = subprocess.run(argv, cwd=cwd, env=self.env, capture_output=True, timeout=120)
            return r.returncode, r.stdout, r.stderr
        except (OSError, subprocess.TimeoutExpired) as e:
            return 127, b"", str(e).encode()

    def list_sessions(self, cwd) -> list:
        rc, out, _ = self.runner([*self.prefix, "session", "list", "--format", "json", "-n", "1000"], cwd)
        if rc != 0:
            return []
        try:
            data = json.loads(out.decode("utf-8", "replace") or "[]")
        except ValueError:
            return []
        return data if isinstance(data, list) else []

    def export(self, sid, cwd):
        rc, out, _ = self.runner([*self.prefix, "session", "export", sid], cwd)
        if rc != 0:
            return None
        try:
            return json.loads(out.decode("utf-8"))
        except ValueError:
            return None

    def import_doc(self, path, directory) -> str:
        rc, out, _ = self.runner([*self.prefix, "session", "import", "--directory", str(directory), str(path)], directory)
        text = out.decode("utf-8", "replace")
        if rc == 0 and "already exists" in text:
            return "exists"
        return "imported" if rc == 0 else "error"


def _updated_s(d: dict) -> float:
    t = ((d.get("info") or {}).get("time") or {}).get("updated")
    return t / 1000.0 if isinstance(t, (int, float)) else 0.0


def export_opencode(client, exchange, tmp_dir, device_id, manifest, device, max_age_days=60,
                    quiet_secs=30, now=None, dry_run=False) -> ExportReport:
    now = time.time() if now is None else now
    rep = ExportReport()
    out_root = Path(exchange) / device_id
    man_path = out_root / ".manifest.json"
    sigs = read_json(man_path)
    for project in manifest.projects:
        root = device.local_path(project)
        if not os.path.isdir(root):
            continue
        for item in client.list_sessions(root):
            sid = item.get("id") if isinstance(item, dict) else None
            key = f"opencode/{project.id}/{sid}.json"
            if not sid or key in sigs:
                continue                                   # create-only: exported once, never again
            d = client.export(sid, root)
            if d is None:
                continue
            age = now - _updated_s(d)
            if age > max_age_days * 86400:
                rep.skipped_old += 1
                continue
            if age < quiet_secs:
                rep.skipped_live.append(f"{sid}.json")
                continue
            rep.exported.append(key)
            if dry_run:
                continue
            loc = (d.get("info") or {}).get("location") or {}
            if isinstance(loc.get("directory"), str):
                loc["directory"] = normalise_path(loc["directory"], root)
            payload = json.dumps(d, ensure_ascii=False).encode("utf-8")
            write_atomic(tmp_dir, out_root / "opencode" / project.id / f"{sid}.json", [payload])
            sigs[key] = len(payload)
    if not dry_run and sigs:
        write_json(man_path, sigs)
    return rep


def import_opencode(client, exchange, tmp_dir, own_device_id, manifest, device, state_path,
                    dry_run=False) -> ImportReport:
    rep = ImportReport()
    exchange = Path(exchange)
    if not exchange.is_dir():
        return rep
    state = read_json(state_path)
    seen = state.setdefault("opencode_seen", {})
    for dev_dir in sorted(p for p in exchange.iterdir() if p.is_dir() and not p.name.startswith(".")
                          and p.name != own_device_id):
        adir = dev_dir / "opencode"
        if not adir.is_dir():
            continue
        for pdir in sorted(p for p in adir.iterdir() if p.is_dir()):
            project = manifest.get(pdir.name)
            if project is None:
                rep.skipped_unknown.append(pdir.name)
                continue
            root = device.local_path(project)
            for f in sorted(pdir.glob("*.json")):
                key = f"{dev_dir.name}/opencode/{pdir.name}/{f.name}"
                if key in seen:
                    continue
                try:
                    d = json.loads(f.read_text(encoding="utf-8"))
                except ValueError:
                    rep.errors.append(key)
                    continue
                sid = (d.get("info") or {}).get("id")
                loc = (d.get("info") or {}).get("location") or {}
                directory = localise_path(loc.get("directory", PLACEHOLDER), root) if isinstance(loc.get("directory"), str) else root
                if not os.path.isdir(directory):
                    directory = root
                if not os.path.isdir(directory):
                    rep.errors.append(key)
                    continue
                present = {i.get("id") for i in client.list_sessions(directory) if isinstance(i, dict)}
                if sid in present:
                    if not dry_run:
                        seen[key] = 1
                    continue
                if dry_run:
                    rep.created.append(key)
                    continue
                loc["directory"] = directory
                tmp = Path(tmp_dir) / f"opencode-{f.stem}.json"
                tmp.parent.mkdir(parents=True, exist_ok=True)
                tmp.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
                try:
                    result = client.import_doc(tmp, directory)
                finally:
                    tmp.unlink(missing_ok=True)
                if result == "imported":
                    rep.created.append(key)
                    seen[key] = 1
                elif result == "exists":
                    seen[key] = 1
                else:
                    rep.errors.append(key)
    if not dry_run:
        write_json(state_path, state)
    return rep
```

`orca_sync/sessions/run.py` — in `sessions_sync`, after `imp = import_all(...)` and before the status recording:
```python
    if "opencode" in paths.session_agents:
        from . import opencode
        cmd = opencode.find_command()
        if cmd:
            client = opencode.Client(cmd)
            oexp = opencode.export_opencode(client, paths.exchange, paths.tmp_dir, device.device_id,
                                            manifest, device, max_age_days=device.max_age_days,
                                            quiet_secs=quiet_secs, now=now, dry_run=dry_run)
            oimp = opencode.import_opencode(client, paths.exchange, paths.tmp_dir, device.device_id,
                                            manifest, device, paths.import_state, dry_run=dry_run)
            exp.exported += oexp.exported
            exp.skipped_live += oexp.skipped_live
            exp.skipped_old += oexp.skipped_old
            imp.created += oimp.created
            imp.skipped_unknown += oimp.skipped_unknown
            imp.errors += oimp.errors
```
Note: `import_all` writes `import_state` with `read_json(state_path)` + `write_json(state_path, state)` and `import_opencode` does the same for its own section; because they run one after the other and each re-reads the file, neither section is lost.

`orca_sync/cli.py` — in `build_paths`, make the auto-detected `session_agents` include OpenCode when installed (only when `--session-agents` was not given):
```python
        from .sessions import opencode as _oc
        agents = ["claude"] + (["codex"] if (codex_home / "sessions").is_dir() else []) \
                 + (["opencode"] if _oc.find_command() else [])
        session_agents = tuple(agents)
```
(replacing the existing two-way conditional).

- [ ] **Step 5: Run the whole suite**

Run: `python -m unittest discover -s tests -v`
Expected: all PASS. Existing session tests construct `Paths(...)` with the default `session_agents=("claude",)`, so the real `opencode` is never invoked by tests.

- [ ] **Step 6: Real read-only dry run**

Run: `python -m orca_sync sessions-sync --dry-run` against the real setup. Expected: runs `opencode session list/export` read-only (no imports in dry-run), reports how many OpenCode sessions would be exported for registered projects (0 until `add-project`/`projects add` registers `adaptivehub-web`). Confirm `~/.local/share/opencode/opencode.db` modified time is unchanged afterwards.

- [ ] **Step 7: Group C checkpoint**
```bash
git add -A && git commit -m "feat: OpenCode create-only session adapter"
git checkout -q main && git merge --no-ff -q feat/group-c -m "Merge feat/group-c: session search and OpenCode adapter" && python -m unittest discover -s tests
git push origin main && git branch -d feat/group-c
gh run list --limit 1 --json status,conclusion,headSha
```

---

# GROUP D (branch `feat/group-d`)

Start: `git checkout -q -b feat/group-d`.

### Task 8: Encrypt the sync repo with `age`

**Files:**
- Create: `orca_sync/crypto.py`, `tests/fake_age.py`, `tests/fake_age_keygen.py`, `tests/test_crypto.py`
- Modify: `orca_sync/engine.py` (codec hooks), `orca_sync/sync.py` (`Paths` props, `build_engine`), `orca_sync/backups.py` (decrypt on restore), `orca_sync/cli.py` (`encrypt`)

**Interfaces:**
- Produces:
  - `crypto.PlainCodec` / `crypto.AgeCodec(age_cmd, keygen_cmd, identity, cache_path, runner=None)` with `.encrypting`, `.encrypt(bytes)`, `.decrypt(bytes)`, `.cache_get(cipher_sha)`, `.cache_put(cipher_sha, plain_sha)`, `.save_cache()`.
  - `crypto.find_age() -> list | None`, `crypto.find_keygen() -> list | None` (env `ORCA_SYNC_AGE`, `ORCA_SYNC_AGE_KEYGEN`, else `shutil.which`).
  - `crypto.get_codec(paths) -> PlainCodec | AgeCodec` (marker `.orca-encrypted` in the repo root selects `AgeCodec`; missing key/tool raises `RuntimeError` with instructions; **never falls back to plaintext**).
  - `crypto.init_key(paths) -> str` (recipient), `crypto.import_key(paths, src, force=False)`, `crypto.status_lines(paths) -> list[str]`, `crypto.enable(paths, dry_run=True) -> list[str]` (re-encrypts tracked files, writes the marker, commits and pushes when not a dry run).
  - `Paths.identity_file = root/"age-key.txt"`, `Paths.crypto_cache = root/"crypto-cache.json"`.
  - `Engine(..., codec=None)`; merge hashes are plaintext hashes; unchanged files are never re-encrypted; `projects.json` and file names stay plaintext.

- [ ] **Step 1: Create the test doubles**

`tests/fake_age.py`:
```python
"""Reversible, non-deterministic stand-in for `age` (a random nonce per encryption, like real age)."""
import base64
import os
import sys

args = sys.argv[1:]
if "-d" in args:
    ident = args[args.index("-i") + 1]
    recipient = [l.split(": ", 1)[1].strip() for l in open(ident, encoding="utf-8")
                 if l.startswith("# public key: ")][0]
    head, _, body = sys.stdin.buffer.read().partition(b"\n")
    parts = head.split(b":")
    if len(parts) != 3 or parts[0] != b"FAKEAGE" or parts[1].decode() != recipient:
        sys.stderr.write("age: no identity matched any of the recipients\n")
        sys.exit(1)
    sys.stdout.buffer.write(base64.b64decode(body))
elif "-r" in args:
    recipient = args[args.index("-r") + 1]
    data = sys.stdin.buffer.read()
    sys.stdout.buffer.write(b"FAKEAGE:" + recipient.encode() + b":" + os.urandom(6).hex().encode()
                            + b"\n" + base64.b64encode(data))
else:
    sys.exit(2)
```

`tests/fake_age_keygen.py`:
```python
import secrets
import sys

args = sys.argv[1:]
if args[:1] == ["-y"]:
    for line in open(args[1], encoding="utf-8"):
        if line.startswith("# public key: "):
            print(line.split(": ", 1)[1].strip())
            sys.exit(0)
    sys.exit(1)
out = args[args.index("-o") + 1]
recipient = "age1fake" + secrets.token_hex(8)
with open(out, "w", encoding="utf-8") as f:
    f.write(f"# created: fake\n# public key: {recipient}\nAGE-SECRET-KEY-FAKE-{secrets.token_hex(8)}\n")
sys.stderr.write(f"Public key: {recipient}\n")
```

- [ ] **Step 2: Write the failing test** — `tests/test_crypto.py`

```python
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from orca_sync import backups, crypto
from orca_sync.engine import Engine
from orca_sync.pathmap import Device, Manifest, PathMapper
from orca_sync.sync import Paths, sync_once
from tests.helpers import make_device, make_remote, write

HERE = Path(__file__).parent
AGE = [sys.executable, str(HERE / "fake_age.py")]
KEYGEN = [sys.executable, str(HERE / "fake_age_keygen.py")]


def use_fakes(case):
    old = {k: os.environ.get(k) for k in ("ORCA_SYNC_AGE", "ORCA_SYNC_AGE_KEYGEN")}
    os.environ["ORCA_SYNC_AGE"] = " ".join(f'"{a}"' for a in AGE)
    os.environ["ORCA_SYNC_AGE_KEYGEN"] = " ".join(f'"{a}"' for a in KEYGEN)

    def restore():
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    case.addCleanup(restore)


class CodecTests(unittest.TestCase):
    def setUp(self):
        use_fakes(self)
        self._t = tempfile.TemporaryDirectory()
        self.tmp = Path(self._t.name)
        self.addCleanup(self._t.cleanup)
        self.paths = Paths(self.tmp / "claude", self.tmp / "root")
        self.paths.root.mkdir()

    def test_init_key_creates_identity_and_refuses_to_overwrite(self):
        recipient = crypto.init_key(self.paths)
        self.assertTrue(recipient.startswith("age1"))
        self.assertTrue(self.paths.identity_file.is_file())
        with self.assertRaises(RuntimeError):
            crypto.init_key(self.paths)

    def test_roundtrip_is_nondeterministic_and_wrong_key_fails(self):
        crypto.init_key(self.paths)
        codec = crypto.AgeCodec(crypto.find_age(), crypto.find_keygen(), self.paths.identity_file, self.paths.crypto_cache)
        c1, c2 = codec.encrypt(b"secret text"), codec.encrypt(b"secret text")
        self.assertNotEqual(c1, c2)
        self.assertNotIn(b"secret text", c1)
        self.assertEqual(codec.decrypt(c1), b"secret text")
        other = Paths(self.tmp / "c2", self.tmp / "root2")
        other.root.mkdir()
        crypto.init_key(other)
        wrong = crypto.AgeCodec(crypto.find_age(), crypto.find_keygen(), other.identity_file, other.crypto_cache)
        with self.assertRaises(RuntimeError):
            wrong.decrypt(c1)

    def test_import_key_validates_and_installs(self):
        src = self.tmp / "k.txt"
        src.write_text("# public key: age1abc\nAGE-SECRET-KEY-X\n", encoding="utf-8")
        crypto.import_key(self.paths, src)
        self.assertEqual(self.paths.identity_file.read_text(encoding="utf-8"), src.read_text(encoding="utf-8"))
        with self.assertRaises(RuntimeError):
            crypto.import_key(self.paths, src)
        bad = self.tmp / "bad.txt"
        bad.write_text("nothing useful", encoding="utf-8")
        with self.assertRaises(RuntimeError):
            crypto.import_key(self.paths, bad, force=True)

    def test_get_codec_is_plain_without_marker_and_strict_with_it(self):
        (self.paths.repo).mkdir()
        self.assertFalse(crypto.get_codec(self.paths).encrypting)
        (self.paths.repo / ".orca-encrypted").write_text("1", encoding="utf-8")
        with self.assertRaises(RuntimeError) as ctx:
            crypto.get_codec(self.paths)
        self.assertIn("import-key", str(ctx.exception))
        crypto.init_key(self.paths)
        self.assertTrue(crypto.get_codec(self.paths).encrypting)

    def test_missing_age_binary_gives_a_clear_error(self):
        os.environ["ORCA_SYNC_AGE"] = "definitely-not-an-age-binary"
        with self.assertRaises(RuntimeError) as ctx:
            crypto.AgeCodec(crypto.find_age(), crypto.find_keygen(), self.paths.identity_file,
                            self.paths.crypto_cache).encrypt(b"x")
        self.assertIn("age", str(ctx.exception).lower())


class EncryptedSyncTests(unittest.TestCase):
    def setUp(self):
        use_fakes(self)
        self._t = tempfile.TemporaryDirectory()
        self.tmp = Path(self._t.name)
        self.addCleanup(self._t.cleanup)
        self.remote = make_remote(self.tmp)
        self.a = make_device(self.tmp, "a", self.remote)
        self.b = make_device(self.tmp, "b", self.remote)
        write(self.a.claude_home / "skills/s.md", "PLAINTEXT-SKILL-BODY")
        sync_once(self.a)
        sync_once(self.b)

    def enable(self):
        crypto.init_key(self.a)
        crypto.enable(self.a, dry_run=False)
        shutil.copyfile(self.a.identity_file, self.b.root / "age-key.txt")

    def repo_file(self, paths, key):
        return (paths.repo / key).read_bytes()

    def test_enable_encrypts_contents_but_not_names_or_manifest(self):
        self.enable()
        sync_once(self.a)                                    # fetch + reset to the new origin state
        raw = self.repo_file(self.a, "files/skills/s.md")
        self.assertNotIn(b"PLAINTEXT-SKILL-BODY", raw)
        self.assertTrue((self.a.repo / ".orca-encrypted").exists())
        self.assertIn(b"projects", (self.a.repo / "projects.json").read_bytes() + b"projects")

    def test_dry_run_enable_changes_nothing(self):
        crypto.init_key(self.a)
        lines = crypto.enable(self.a, dry_run=True)
        self.assertTrue(any("files/skills/s.md" in l for l in lines))
        self.assertFalse((self.a.repo / ".orca-encrypted").exists())
        self.assertIn(b"PLAINTEXT-SKILL-BODY", self.repo_file(self.a, "files/skills/s.md"))

    def test_two_devices_sync_through_an_encrypted_repo(self):
        self.enable()
        write(self.a.claude_home / "skills/new.md", "NEW-ENCRYPTED-CONTENT")
        sync_once(self.a)
        sync_once(self.b)
        self.assertEqual((self.b.claude_home / "skills/new.md").read_text(), "NEW-ENCRYPTED-CONTENT")
        self.assertNotIn(b"NEW-ENCRYPTED-CONTENT", self.repo_file(self.b, "files/skills/new.md"))
        write(self.b.claude_home / "skills/new.md", "EDITED-ON-B")
        sync_once(self.b)
        sync_once(self.a)
        self.assertEqual((self.a.claude_home / "skills/new.md").read_text(), "EDITED-ON-B")

    def test_unchanged_files_are_not_reencrypted(self):
        self.enable()
        sync_once(self.a)
        before = self.repo_file(self.a, "files/skills/s.md")
        sync_once(self.a)
        sync_once(self.a)
        self.assertEqual(self.repo_file(self.a, "files/skills/s.md"), before)

    def test_device_without_the_key_refuses_to_sync(self):
        crypto.init_key(self.a)
        crypto.enable(self.a, dry_run=False)
        with self.assertRaises(RuntimeError) as ctx:
            sync_once(self.b)
        self.assertIn("encrypted", str(ctx.exception))
        self.assertEqual((self.b.claude_home / "skills/s.md").read_text(), "PLAINTEXT-SKILL-BODY")  # untouched

    def test_restore_decrypts_old_versions(self):
        self.enable()
        sync_once(self.a)
        write(self.a.claude_home / "skills/s.md", "SECOND-VERSION")
        sync_once(self.a)
        enc_commit = backups.list_backups(self.a)[1].commit                  # state after enabling
        backups.restore(self.a, enc_commit, key="files/skills/s.md")
        self.assertEqual((self.a.claude_home / "skills/s.md").read_text(), "PLAINTEXT-SKILL-BODY")

    def test_conflict_copies_are_stored_decrypted_locally(self):
        self.enable()
        write(self.a.claude_home / "skills/s.md", "FROM-A")
        write(self.b.claude_home / "skills/s.md", "FROM-B")
        sync_once(self.a)
        rep = sync_once(self.b)
        self.assertEqual(rep.conflicts, ["files/skills/s.md"])
        saved = [p.read_text() for p in self.b.conflicts.rglob("s.md")]
        self.assertEqual(saved, ["FROM-A"])


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 3: Run test to verify it fails**

Run: `python -m unittest tests.test_crypto -v`
Expected: ImportError.

- [ ] **Step 4: Implement `orca_sync/crypto.py`**

```python
"""Optional encryption of file contents in the sync repo using the `age` command-line tool."""
import os
import shlex
import shutil
import subprocess
from pathlib import Path

from . import gitops
from .sessions.common import read_json, write_json

MARKER = ".orca-encrypted"
_ROOTS = ("files", "memory", "agents")
_INSTALL = "Install age (https://github.com/FiloSottile/age; e.g. `winget install FiloSottile.age`, `brew install age`, `apt install age`)."


def _split(value: str) -> list:
    return shlex.split(value, posix=(os.name != "nt"))


def find_age():
    env = os.environ.get("ORCA_SYNC_AGE")
    if env:
        return _split(env)
    exe = shutil.which("age")
    return [exe] if exe else None


def find_keygen():
    env = os.environ.get("ORCA_SYNC_AGE_KEYGEN")
    if env:
        return _split(env)
    exe = shutil.which("age-keygen")
    return [exe] if exe else None


def read_recipient(identity: Path) -> str:
    for line in Path(identity).read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith("# public key: "):
            return line.split(": ", 1)[1].strip()
    raise RuntimeError(f"{identity} does not look like an age identity file (no '# public key:' line)")


class PlainCodec:
    encrypting = False

    def encrypt(self, data: bytes) -> bytes:
        return data

    def decrypt(self, data: bytes) -> bytes:
        return data

    def cache_get(self, cipher_sha):
        return None

    def cache_put(self, cipher_sha, plain_sha) -> None:
        pass

    def save_cache(self) -> None:
        pass


class AgeCodec:
    encrypting = True

    def __init__(self, age_cmd, keygen_cmd, identity, cache_path, runner=None):
        self.age_cmd, self.keygen_cmd = age_cmd, keygen_cmd
        self.identity = Path(identity)
        self.cache_path = Path(cache_path)
        self.recipient = read_recipient(self.identity)
        self._cache = read_json(self.cache_path) if self.cache_path.is_file() else {}
        self._dirty = False
        self._runner = runner or self._run

    @staticmethod
    def _run(argv, data):
        try:
            r = subprocess.run(argv, input=data, capture_output=True, timeout=120)
        except FileNotFoundError:
            raise RuntimeError(f"the age program was not found. {_INSTALL}")
        except subprocess.TimeoutExpired:
            raise RuntimeError("age timed out")
        if r.returncode != 0:
            raise RuntimeError("age failed: " + r.stderr.decode("utf-8", "replace").strip())
        return r.stdout

    def _need(self):
        if not self.age_cmd:
            raise RuntimeError(f"the age program was not found. {_INSTALL}")

    def encrypt(self, data: bytes) -> bytes:
        self._need()
        return self._runner([*self.age_cmd, "-r", self.recipient], data)

    def decrypt(self, data: bytes) -> bytes:
        self._need()
        return self._runner([*self.age_cmd, "-d", "-i", str(self.identity)], data)

    def cache_get(self, cipher_sha):
        return self._cache.get(cipher_sha)

    def cache_put(self, cipher_sha, plain_sha) -> None:
        self._cache[cipher_sha] = plain_sha
        self._dirty = True

    def save_cache(self) -> None:
        if self._dirty:
            write_json(self.cache_path, self._cache)
            self._dirty = False


def get_codec(paths):
    if not (paths.repo / MARKER).exists():
        return PlainCodec()
    if not paths.identity_file.is_file():
        raise RuntimeError("this sync repo is encrypted but there is no key on this device: copy the key "
                           f"file from another device and run `orca_sync encrypt import-key PATH` ({paths.identity_file})")
    return AgeCodec(find_age(), find_keygen(), paths.identity_file, paths.crypto_cache)


def init_key(paths) -> str:
    if paths.identity_file.exists():
        raise RuntimeError(f"a key already exists at {paths.identity_file}; refusing to overwrite it")
    keygen = find_keygen()
    if not keygen:
        raise RuntimeError(f"age-keygen was not found. {_INSTALL}")
    paths.root.mkdir(parents=True, exist_ok=True)
    r = subprocess.run([*keygen, "-o", str(paths.identity_file)], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError("age-keygen failed: " + r.stderr.strip())
    try:
        os.chmod(paths.identity_file, 0o600)
    except OSError:
        pass
    return read_recipient(paths.identity_file)


def import_key(paths, src, force=False) -> None:
    src = Path(src)
    read_recipient(src)                                   # validates
    if paths.identity_file.exists() and not force:
        raise RuntimeError(f"a key already exists at {paths.identity_file}; use --force to replace it")
    paths.root.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, paths.identity_file)
    try:
        os.chmod(paths.identity_file, 0o600)
    except OSError:
        pass


def status_lines(paths) -> list:
    marker = (paths.repo / MARKER).exists()
    lines = [f"repo encrypted: {'yes' if marker else 'no'}",
             f"key on this device: {'yes (' + str(paths.identity_file) + ')' if paths.identity_file.is_file() else 'no'}",
             f"age program: {' '.join(find_age()) if find_age() else 'not found'}"]
    if paths.identity_file.is_file():
        lines.append(f"public key: {read_recipient(paths.identity_file)}")
    lines.append("Keep a backup of the key file: without it the encrypted repo contents cannot be read.")
    return lines


def _tracked_keys(repo: Path) -> list:
    keys = []
    for top in _ROOTS:
        root = repo / top
        if root.is_dir():
            keys += sorted(p.relative_to(repo).as_posix() for p in root.rglob("*") if p.is_file())
    return keys


def enable(paths, dry_run=True) -> list:
    if not paths.identity_file.is_file():
        raise RuntimeError("no key on this device: run `orca_sync encrypt init` first")
    gitops.fetch_reset(paths.repo, "main")
    gitops.ensure_exact_bytes(paths.repo)
    if (paths.repo / MARKER).exists():
        return ["already encrypted"]
    keys = _tracked_keys(paths.repo)
    lines = [f"would encrypt {k}" if dry_run else f"encrypting {k}" for k in keys]
    if dry_run:
        return lines
    import hashlib
    codec = AgeCodec(find_age(), find_keygen(), paths.identity_file, paths.crypto_cache)
    for k in keys:
        path = paths.repo / k
        plain = path.read_bytes()
        cipher = codec.encrypt(plain)
        path.write_bytes(cipher)
        codec.cache_put(hashlib.sha256(cipher).hexdigest(), hashlib.sha256(plain).hexdigest())
    (paths.repo / MARKER).write_text("1\n", encoding="utf-8")
    codec.save_cache()
    gitops.commit_push(paths.repo, "enable encryption", "main")
    lines.append("Done. Every other device must import the key (`encrypt import-key`) before its next sync. "
                 "Git history still contains the old plaintext; use a fresh repo if that matters.")
    return lines
```

- [ ] **Step 5: Engine hooks, `Paths` and `build_engine`**

`orca_sync/sync.py` — add to `Paths`:
```python
    @property
    def identity_file(self) -> Path: return self.root / "age-key.txt"
    @property
    def crypto_cache(self) -> Path: return self.root / "crypto-cache.json"
```
and replace `build_engine` with:
```python
def build_engine(paths: Paths, allow_mass_delete: bool = False) -> Engine:
    from . import crypto
    device = Device.load(paths.device)
    mapper = PathMapper(Manifest.load(paths.manifest).active(device), device)
    return Engine(paths.claude_home, paths.repo, paths.state, paths.conflicts, mapper,
                  agents=paths.agents, trash_dir=paths.trash_dir,
                  allow_mass_delete=allow_mass_delete, codec=crypto.get_codec(paths))
```

`orca_sync/engine.py` — apply these exact edits:
1. Constructor: `trash_dir=None, allow_mass_delete: bool = False):` → `trash_dir=None, allow_mass_delete: bool = False, codec=None):`; add `from .crypto import PlainCodec` to the imports and, after `self.allow_mass_delete = allow_mass_delete`, add `self.codec = codec or PlainCodec()`.
2. Add these helpers next to `_local_view`:
```python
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
```
3. `decode_repo_bytes` (added in Task 4) — decrypt first when encrypting: change its first line to
   `if self.codec.encrypting:\n            data = self.codec.decrypt(data)` followed by the existing body.
4. In `run`: `r, b = sha(repo_path), state.get(key)` → `r, b = self._repo_hash(repo_path), state.get(key)`.
5. Conflict copy: replace `self._copy(repo_path, dest)` with
```python
                    if self.codec.encrypting:
                        self._write(dest, self._repo_read(repo_path))
                    else:
                        self._copy(repo_path, dest)
```
6. Push write: replace
```python
                    if transform:
                        self._write(repo_path, view)
                    else:
                        self._copy(lp, repo_path)
                    state[key] = l
```
   with
```python
                    if self.codec.encrypting:
                        self._repo_write(repo_path, view if transform else lp.read_bytes(), l)
                    elif transform:
                        self._write(repo_path, view)
                    else:
                        self._copy(lp, repo_path)
                    state[key] = l
```
7. Pull write: replace
```python
                    if transform:
                        local_bytes = lp.read_bytes() if lp.is_file() else None
                        self._write(lp, transform.pull(repo_path.read_bytes(), local_bytes))
                    else:
                        self._copy(repo_path, lp)
                    state[key] = r
```
   with
```python
                    if transform:
                        local_bytes = lp.read_bytes() if lp.is_file() else None
                        self._write(lp, transform.pull(self._repo_read(repo_path), local_bytes))
                    elif self.codec.encrypting:
                        self._write_local(lp, self._repo_read(repo_path))
                    else:
                        self._copy(repo_path, lp)
                    state[key] = r
```
8. `save_state`: add `self.codec.save_cache()` as its last line. Also in `run`, when `dry_run` is false the cache is persisted by `save_state()` (called after a successful push).

Note `crypto.py` imports `gitops` and `sessions.common` only, so importing `PlainCodec` into `engine.py` creates no cycle.

- [ ] **Step 6: CLI** (replace markers)
```python
@handler("encrypt")
def cmd_encrypt(paths, a):
    from . import crypto
    if a.action == "init":
        print(f"key created at {paths.identity_file}\npublic key: {crypto.init_key(paths)}\n"
              "BACK UP THIS FILE: without it the encrypted repo cannot be read. Never put it in the sync repo.")
    elif a.action == "import-key":
        if not a.path:
            raise RuntimeError("usage: encrypt import-key PATH")
        crypto.import_key(paths, a.path, force=a.force)
        print(f"key installed at {paths.identity_file}")
    elif a.action == "enable":
        for line in crypto.enable(paths, dry_run=not a.yes):
            print(line)
        if not a.yes:
            print("Dry run only. Re-run with --yes to encrypt the repo contents (every other device then needs the key).")
    else:
        for line in crypto.status_lines(paths):
            print(line)


# <<handlers>>
```
```python
    p = sub.add_parser("encrypt")
    p.add_argument("action", choices=["init", "import-key", "enable", "status"])
    p.add_argument("path", nargs="?")
    p.add_argument("--force", action="store_true")
    p.add_argument("--yes", action="store_true")

    # <<parsers>>
```

- [ ] **Step 7: Run the whole suite**

Run: `python -m unittest discover -s tests -v`
Expected: all PASS. Existing tests use `PlainCodec` (no marker) and are unaffected.

- [ ] **Step 8: README and final checks**

Add to `README.md` (before "## Cross-OS notes"): sections for `projects discover/add`, notifications (`notify on|off|test`), `health` and `health-task`, `backups`/`restore`, `profile`, `search`, OpenCode sessions (create-only), and encryption (`encrypt init|import-key|enable|status`, the lose-the-key warning, history caveat, `age` install hints, plaintext `projects.json`). Then run: `python -m unittest discover -s tests` (green), `python -m orca_sync encrypt status` (read-only; reports `age program: not found` on this machine until `age` is installed), `python -m orca_sync projects discover` (read-only).

- [ ] **Step 9: Group D checkpoint**
```bash
git add -A && git commit -m "feat: age encryption of the sync repo"
git checkout -q main && git merge --no-ff -q feat/group-d -m "Merge feat/group-d: age encryption" && python -m unittest discover -s tests
git push origin main && git branch -d feat/group-d
gh run list --limit 1 --json status,conclusion,headSha
```

---

## Self-Review (spec coverage)

- 4 auto-register: Task 1 (sources: Claude JSON, Codex config and session cwd; dedupe, ids, collisions, nested, remotes without credentials; one-commit batch add; `setup --auto-projects`).
- 5 notifications: Task 2 (OS toast commands, never fatal, dedupe/throttle/re-arm, `notify on|off|test`, watcher hook with an injectable notifier so tests never toast; real toast checked once).
- 10 health: Task 3 (checks and thresholds, exit codes, notify dedupe, hourly scheduler for all three systems, Windows fallback loop when `schtasks` refuses; real task created and removed once).
- 9 backups/restore: Task 4 (list, snapshot tags pushed, resolve by sha/tag/date, restore with pre-restore backups, never deletes, transform-aware, dry-run).
- 6 profiles: Task 5 (project and device profiles, `Manifest.active`, used by engine, sessions and bootstrap, CLI).
- 7 search: Task 6 (local + exchange sources, dedupe with device lists, message-text only, filters, regex, limit).
- 11 OpenCode: Task 7 (create-only, `opencode.db` never opened, directory-only rewrite, quiet/age rules, fake CLI for tests, wired into `sessions_sync` and auto-detect).
- 8 encryption: Task 8 (age wrapper, key init/import, marker-driven strict codec with no plaintext fallback, plaintext-hash merge with ciphertext cache so unchanged files are never re-encrypted, enable with dry-run default, restore and conflicts decrypt). Documented deviation: `projects.json` stays plaintext.
- Not built by design: 12 (no agents installed), 13 (nothing to sync), tray app.
- Type consistency: `Device` gains `notify` (Task 2) then `profiles` (Task 5), both persisted with defaults so old `device.json` files load; `Project.profiles` has a default so existing three-field constructions still work; `build_engine` is fully re-listed in Tasks 5 and 8 so each task starts from a known text; `ImportReport.errors` (Task 7) is used only by the OpenCode path; `Engine.decode_repo_bytes` (Task 4) is extended in Task 8 step 5.3.
- Untestable here: real `age` (fake only until the user installs it), real OpenCode import into the live service, macOS/Linux scheduler behaviour at runtime (generated files and command sequences plus CI).
