# orca-sync: Setup/Autostart, Status/Conflicts, Safe Deletions Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make orca-sync easy to install and keep running (`setup`, `autostart`, single-instance watcher), observable (`status`, `conflicts`), and able to propagate deletions safely (trash, mass-deletion guard).

**Architecture:** New small modules (`lock`, `logfile`, `autostart`, `setup_cmd`, `status`, `stamped`, `conflicts`, `trash`) plus targeted changes to `engine.py`, `sync.py`, `watch.py` and a CLI restructured into a handler registry so later tasks add commands with small edits. OS-specific behaviour is isolated in pure generator functions and injected runners so it is testable on every OS.

**Tech Stack:** Python 3.12 stdlib only, `unittest`.

**Spec:** `docs/superpowers/specs/2026-12-01-setup-status-deletions-design.md`.

## Global Constraints

- Stdlib only; Python 3.12; Windows, macOS, Linux (existing CI matrix). Tests must never create real startup entries or touch the user's real `~/.claude`, `~/.codex`, Startup folder or `~/.orca-sync`.
- No administrator rights are ever required.
- Existing behaviour stays unchanged unless a task says so; all 114 current tests stay green (the conflict-copy layout change in Task 5 must not break `test_conflict_local_wins_and_repo_version_saved`, which is layout-agnostic).
- An edit always beats a deletion. Deletions are propagated only when an `Engine` is given a `trash_dir`; nothing is ever unlinked locally (moved to trash instead).
- Mass-deletion guard: more than `max(10, 20% of tracked files)` deletions in one run are all blocked.
- Every operation that changes files supports `--dry-run` or is reversible (autostart uninstall, conflicts restore, trash restore).
- Run tests with: `python -m unittest discover -s tests -v`

---

## File Structure

```
orca_sync/
  lock.py            # NEW  acquire_singleton, is_running, AlreadyRunning
  logfile.py         # NEW  make_logger
  autostart.py       # NEW  generators, build_plan, install/uninstall/status, make_plan_for_paths
  setup_cmd.py       # NEW  prerequisites, parse_project, run_setup
  status.py          # NEW  record_*, build_status, needs_attention, format_status, check_pending
  stamped.py         # NEW  timestamped entry store shared by conflicts and trash
  conflicts.py       # NEW  list/diff/restore/clear
  trash.py           # NEW  list/restore/purge
  engine.py          # MODIFY  public key_to_path, conflict layout, deletions (Tasks 5, 6)
  sync.py            # MODIFY  Paths props, detect_remote, build_engine, status hooks, trash purge
  watch.py           # MODIFY  lock + status
  cli.py             # REPLACE (Task 3) then extended by small edits at marker comments
tests/
  test_lock_logfile.py, test_autostart.py, test_setup.py, test_status.py,
  test_conflicts.py, test_engine_deletions.py, test_deletions_sync.py, test_trash.py
README.md            # MODIFY
```

---

### Task 1: Single-instance lock, size-capped log, hardened watcher

**Files:**
- Create: `orca_sync/lock.py`, `orca_sync/logfile.py`, `tests/test_lock_logfile.py`
- Modify: `orca_sync/watch.py` (full replacement), `orca_sync/sync.py` (`Paths` properties)

**Interfaces:**
- Produces: `lock.AlreadyRunning(RuntimeError)`; `lock.acquire_singleton(path)` context manager; `lock.is_running(path) -> bool`; `logfile.make_logger(path, max_bytes=1_000_000, keep_bytes=200_000) -> Callable[[str], None]`; `run_watch(..., lock_path=None)`; `Paths.lock_file`, `Paths.watch_log`, `Paths.status_file`, `Paths.trash_dir`.

- [ ] **Step 1: Write the failing test** — `tests/test_lock_logfile.py`

```python
import tempfile
import unittest
from pathlib import Path
from orca_sync.lock import AlreadyRunning, acquire_singleton, is_running
from orca_sync.logfile import make_logger
from orca_sync.sync import Paths
from orca_sync.watch import run_watch


class LockTests(unittest.TestCase):
    def test_second_holder_is_refused_and_probe_sees_it(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "sub" / "watch.lock"
            self.assertFalse(is_running(p))
            with acquire_singleton(p):
                self.assertTrue(is_running(p))
                with self.assertRaises(AlreadyRunning):
                    with acquire_singleton(p):
                        pass
            self.assertFalse(is_running(p))
            with acquire_singleton(p):   # reusable after release
                pass


class LogTests(unittest.TestCase):
    def test_lines_are_timestamped_and_appended(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "logs" / "w.log"
            log = make_logger(p)
            log("hello")
            log("world")
            lines = p.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 2)
            self.assertRegex(lines[0], r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d hello$")

    def test_file_is_trimmed_to_whole_recent_lines(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "w.log"
            log = make_logger(p, max_bytes=500, keep_bytes=200)
            for i in range(60):
                log(f"line number {i:03d}")
            text = p.read_text(encoding="utf-8")
            self.assertLess(len(text.encode("utf-8")), 500 + 60)
            self.assertIn("line number 059", text)
            self.assertNotIn("line number 000", text)
            self.assertTrue(text.splitlines()[0].startswith("20"))  # starts on a line boundary


class WatchLockTests(unittest.TestCase):
    def test_watch_refuses_to_run_twice(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            paths = Paths(d / "claude", d / "root")
            (d / "root").mkdir()
            lock = paths.lock_file
            with acquire_singleton(lock):
                with self.assertRaises(AlreadyRunning):
                    run_watch(paths, with_config=False, iterations=1, lock_path=lock,
                              log=lambda m: None)


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m unittest tests.test_lock_logfile -v`
Expected: ImportError (`orca_sync.lock`).

- [ ] **Step 3: Implement**

`orca_sync/lock.py`:
```python
"""Single-instance lock held for the lifetime of a process (no admin rights, no PID files)."""
import os
from contextlib import contextmanager
from pathlib import Path


class AlreadyRunning(RuntimeError):
    pass


def _lock(fd: int) -> None:
    if os.name == "nt":
        import msvcrt
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)


def _unlock(fd: int) -> None:
    if os.name == "nt":
        import msvcrt
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    else:
        import fcntl
        fcntl.flock(fd, fcntl.LOCK_UN)


@contextmanager
def acquire_singleton(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT)
    try:
        if os.fstat(fd).st_size == 0:
            os.write(fd, b"0")
        try:
            _lock(fd)
        except OSError:
            raise AlreadyRunning(f"another orca-sync watcher is already running ({path})")
        try:
            yield
        finally:
            _unlock(fd)
    finally:
        os.close(fd)


def is_running(path) -> bool:
    """True if some process currently holds the lock."""
    path = Path(path)
    if not path.is_file():
        return False
    fd = os.open(path, os.O_RDWR)
    try:
        try:
            _lock(fd)
        except OSError:
            return True
        _unlock(fd)
        return False
    finally:
        os.close(fd)
```

`orca_sync/logfile.py`:
```python
"""Append-only log with a size cap, for background runs that have no console."""
import time
from pathlib import Path


def make_logger(path, max_bytes: int = 1_000_000, keep_bytes: int = 200_000):
    path = Path(path)

    def log(message: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and path.stat().st_size > max_bytes:
            data = path.read_bytes()[-keep_bytes:]
            nl = data.find(b"\n")
            path.write_bytes(data[nl + 1:] if nl != -1 else data)
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {message}\n")

    return log
```

`orca_sync/watch.py` (full replacement):
```python
import time

from .lock import acquire_singleton
from .sessions.run import sessions_sync
from .sync import sync_once


def _loop(paths, interval, config_every, with_config, iterations, sleep, log) -> None:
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


def run_watch(paths, interval=30, config_every=600, with_config=True, iterations=None,
              sleep=time.sleep, log=print, lock_path=None) -> None:
    if lock_path is None:
        _loop(paths, interval, config_every, with_config, iterations, sleep, log)
        return
    with acquire_singleton(lock_path):
        _loop(paths, interval, config_every, with_config, iterations, sleep, log)
```

`orca_sync/sync.py` — add four properties to `Paths` (next to `import_state`):
```python
    @property
    def lock_file(self) -> Path: return self.root / "watch.lock"
    @property
    def watch_log(self) -> Path: return self.root / "watch.log"
    @property
    def status_file(self) -> Path: return self.root / "status.json"
    @property
    def trash_dir(self) -> Path: return self.root / "trash"
```

- [ ] **Step 4: Run the whole suite**

Run: `python -m unittest discover -s tests -v`
Expected: all PASS (the existing `test_watch_runs_requested_iterations_and_logs_changes` still works because `lock_path` defaults to `None`).

- [ ] **Step 5: Commit**

```bash
git add -A
git commit -m "feat: single-instance watcher lock and size-capped log"
```

---

### Task 2: Autostart (Windows Startup folder, macOS LaunchAgent, Linux systemd/XDG)

**Files:**
- Create: `orca_sync/autostart.py`, `tests/test_autostart.py`

**Interfaces:**
- Consumes: `Paths` (`root`, `claude_home`, `exchange_dir`, `codex_home`, `watch_log`).
- Produces:
  - `LABEL = "com.orca-sync.watch"`.
  - `watch_args(root, claude_home, exchange_dir, codex_home, log_file) -> list[str]` (arguments after the interpreter).
  - `windows_vbs(python_w, args) -> str`, `launchd_plist(python, args, log_path) -> str`, `systemd_unit(python, args) -> str`, `xdg_desktop(python, args) -> str`.
  - `AutostartPlan(system, path, content, post_install: list[tuple[list[str], bool]], pre_uninstall: list[list[str]])` — each post-install command is `(argv, must_succeed)`.
  - `build_plan(system, home, appdata, python, python_w, args, log_path, uid=0, has_systemctl=True) -> AutostartPlan`.
  - `install(plan, runner=None) -> None`, `uninstall(plan, runner=None) -> bool`, `status(plan) -> dict` (`installed: bool`, `path: str`, `current: bool`).
  - `detect_system() -> str` (`"windows" | "darwin" | "linux"`), `make_plan_for_paths(paths, **overrides) -> AutostartPlan`.
  - A `runner` is `Callable[[list[str]], int]` returning the exit code; the default runs the command without a shell.

- [ ] **Step 1: Write the failing test** — `tests/test_autostart.py`

```python
import tempfile
import unittest
from pathlib import Path
from orca_sync import autostart as au
from orca_sync.sync import Paths

PY = r"C:\Program Files\Python312\python.exe"
PYW = r"C:\Program Files\Python312\pythonw.exe"
ARGS = ["-m", "orca_sync", "--root", r"C:\Users\a\.orca-sync", "watch", "--log-file", r"C:\Users\a\.orca-sync\watch.log"]


class GeneratorTests(unittest.TestCase):
    def test_watch_args(self):
        a = au.watch_args(Path("/r"), Path("/c"), None, None, Path("/r/w.log"))
        self.assertEqual(a[:2], ["-m", "orca_sync"])
        self.assertIn("--root", a)
        self.assertNotIn("--exchange", a)
        self.assertEqual(a[-3:], ["watch", "--log-file", str(Path("/r/w.log"))])
        b = au.watch_args(Path("/r"), Path("/c"), Path("/e"), Path("/x"), Path("/r/w.log"))
        self.assertIn("--exchange", b)
        self.assertIn("--codex-home", b)

    def test_vbs_quotes_every_part_and_runs_hidden(self):
        vbs = au.windows_vbs(PYW, ARGS)
        self.assertIn('CreateObject("WScript.Shell").Run', vbs)
        self.assertIn('""C:\\Program Files\\Python312\\pythonw.exe""', vbs)
        self.assertIn('""watch""', vbs)
        self.assertTrue(vbs.rstrip().endswith(", 0, False"))

    def test_plist(self):
        p = au.launchd_plist("/usr/bin/python3", ["-m", "orca_sync", "watch"], "/tmp/a&b.log")
        self.assertIn("<string>com.orca-sync.watch</string>", p)
        self.assertIn("<string>/usr/bin/python3</string>", p)
        self.assertIn("<key>KeepAlive</key><true/>", p)
        self.assertIn("/tmp/a&amp;b.log", p)

    def test_systemd_and_xdg_quote_paths_with_spaces(self):
        u = au.systemd_unit("/usr/bin/python3", ["-m", "orca_sync", "--root", "/home/a b/.orca-sync", "watch"])
        self.assertIn("ExecStart=/usr/bin/python3 -m orca_sync --root '/home/a b/.orca-sync' watch", u)
        self.assertIn("WantedBy=default.target", u)
        d = au.xdg_desktop("/usr/bin/python3", ["-m", "orca_sync", "watch"])
        self.assertIn("Exec=/usr/bin/python3 -m orca_sync watch", d)


class PlanTests(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.tmp = Path(self._t.name)
        self.addCleanup(self._t.cleanup)
        self.calls = []

    def runner(self, argv):
        self.calls.append(argv)
        return 0

    def plan(self, system, **kw):
        return au.build_plan(system, self.tmp / "home", str(self.tmp / "appdata"), "/py", "/pyw",
                             ["-m", "orca_sync", "watch"], "/log", uid=501, **kw)

    def test_paths_per_system(self):
        self.assertEqual(self.plan("windows").path,
                         self.tmp / "appdata" / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / "orca-sync.vbs")
        self.assertEqual(self.plan("darwin").path,
                         self.tmp / "home" / "Library" / "LaunchAgents" / "com.orca-sync.watch.plist")
        self.assertEqual(self.plan("linux").path,
                         self.tmp / "home" / ".config" / "systemd" / "user" / "orca-sync.service")
        self.assertEqual(self.plan("linux", has_systemctl=False).path,
                         self.tmp / "home" / ".config" / "autostart" / "orca-sync.desktop")

    def test_windows_install_status_uninstall_without_commands(self):
        plan = self.plan("windows")
        self.assertFalse(au.status(plan)["installed"])
        au.install(plan, self.runner)
        self.assertTrue(plan.path.is_file())
        self.assertEqual(self.calls, [])
        st = au.status(plan)
        self.assertEqual((st["installed"], st["current"]), (True, True))
        self.assertTrue(au.uninstall(plan, self.runner))
        self.assertFalse(plan.path.exists())
        self.assertFalse(au.uninstall(plan, self.runner))

    def test_install_is_idempotent_and_detects_stale_content(self):
        plan = self.plan("windows")
        au.install(plan, self.runner)
        au.install(plan, self.runner)
        plan.path.write_text("old", encoding="utf-8")
        self.assertEqual(au.status(plan)["current"], False)

    def test_macos_commands(self):
        plan = self.plan("darwin")
        au.install(plan, self.runner)
        self.assertEqual(self.calls[0][:2], ["launchctl", "bootout"])
        self.assertEqual(self.calls[1], ["launchctl", "bootstrap", "gui/501", str(plan.path)])
        self.calls.clear()
        au.uninstall(plan, self.runner)
        self.assertEqual(self.calls, [["launchctl", "bootout", "gui/501/com.orca-sync.watch"]])

    def test_linux_commands(self):
        plan = self.plan("linux")
        au.install(plan, self.runner)
        self.assertEqual(self.calls[0], ["systemctl", "--user", "daemon-reload"])
        self.assertEqual(self.calls[1], ["systemctl", "--user", "enable", "--now", "orca-sync.service"])

    def test_failing_required_command_raises_but_optional_does_not(self):
        plan = self.plan("linux")
        with self.assertRaises(RuntimeError):
            au.install(plan, lambda argv: 1)
        mac = self.plan("darwin")
        codes = iter([1, 0])          # bootout fails (ignored), bootstrap succeeds
        au.install(mac, lambda argv: next(codes))

    def test_make_plan_for_paths_uses_given_overrides(self):
        paths = Paths(self.tmp / "claude", self.tmp / "root", exchange_dir=self.tmp / "ex")
        plan = au.make_plan_for_paths(paths, system="linux", home=self.tmp / "h", appdata=None,
                                      python="/py", python_w="/py", uid=1000, has_systemctl=True)
        self.assertEqual(plan.system, "linux")
        self.assertIn(str(self.tmp / "ex"), plan.content)
        self.assertIn(str(paths.watch_log), plan.content)


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m unittest tests.test_autostart -v`
Expected: ImportError.

- [ ] **Step 3: Implement** — `orca_sync/autostart.py`

```python
"""Per-user autostart for `orca_sync watch`. No administrator rights."""
import os
import platform
import shlex
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from xml.sax.saxutils import escape

LABEL = "com.orca-sync.watch"


def watch_args(root, claude_home, exchange_dir, codex_home, log_file) -> list:
    args = ["-m", "orca_sync", "--root", str(root), "--claude-home", str(claude_home)]
    if exchange_dir:
        args += ["--exchange", str(exchange_dir)]
    if codex_home:
        args += ["--codex-home", str(codex_home)]
    return args + ["watch", "--log-file", str(log_file)]


def windows_vbs(python_w: str, args: list) -> str:
    parts = " ".join('""' + p + '""' for p in [python_w, *args])
    return 'CreateObject("WScript.Shell").Run "' + parts + '", 0, False\r\n'


def launchd_plist(python: str, args: list, log_path: str) -> str:
    items = "".join(f"    <string>{escape(a)}</string>\n" for a in [python, *args])
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
        '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
        '<plist version="1.0">\n<dict>\n'
        f"  <key>Label</key><string>{LABEL}</string>\n"
        "  <key>ProgramArguments</key>\n  <array>\n"
        f"{items}  </array>\n"
        "  <key>RunAtLoad</key><true/>\n"
        "  <key>KeepAlive</key><true/>\n"
        f"  <key>StandardOutPath</key><string>{escape(log_path)}</string>\n"
        f"  <key>StandardErrorPath</key><string>{escape(log_path)}</string>\n"
        "</dict>\n</plist>\n")


def _quoted(python: str, args: list) -> str:
    return " ".join(shlex.quote(a) for a in [python, *args])


def systemd_unit(python: str, args: list) -> str:
    return ("[Unit]\nDescription=orca-sync watcher\n\n"
            f"[Service]\nExecStart={_quoted(python, args)}\nRestart=on-failure\nRestartSec=30\n\n"
            "[Install]\nWantedBy=default.target\n")


def xdg_desktop(python: str, args: list) -> str:
    return ("[Desktop Entry]\nType=Application\nName=orca-sync\n"
            f"Exec={_quoted(python, args)}\nX-GNOME-Autostart-enabled=true\n")


@dataclass
class AutostartPlan:
    system: str
    path: Path
    content: str
    post_install: list = field(default_factory=list)    # [(argv, must_succeed)]
    pre_uninstall: list = field(default_factory=list)   # [argv] (failures ignored)


def build_plan(system, home, appdata, python, python_w, args, log_path, uid=0,
               has_systemctl=True) -> AutostartPlan:
    home = Path(home)
    if system == "windows":
        path = (Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs"
                / "Startup" / "orca-sync.vbs")
        return AutostartPlan(system, path, windows_vbs(python_w, args))
    if system == "darwin":
        path = home / "Library" / "LaunchAgents" / f"{LABEL}.plist"
        domain = f"gui/{uid}"
        return AutostartPlan(
            system, path, launchd_plist(python, args, log_path),
            post_install=[(["launchctl", "bootout", f"{domain}/{LABEL}"], False),
                          (["launchctl", "bootstrap", domain, str(path)], True)],
            pre_uninstall=[["launchctl", "bootout", f"{domain}/{LABEL}"]])
    if has_systemctl:
        path = home / ".config" / "systemd" / "user" / "orca-sync.service"
        return AutostartPlan(
            system, path, systemd_unit(python, args),
            post_install=[(["systemctl", "--user", "daemon-reload"], True),
                          (["systemctl", "--user", "enable", "--now", "orca-sync.service"], True)],
            pre_uninstall=[["systemctl", "--user", "disable", "--now", "orca-sync.service"]])
    path = home / ".config" / "autostart" / "orca-sync.desktop"
    return AutostartPlan(system, path, xdg_desktop(python, args))


def _default_runner(argv) -> int:
    try:
        return subprocess.run(argv, capture_output=True).returncode
    except FileNotFoundError:
        return 127


def install(plan: AutostartPlan, runner=None) -> None:
    runner = runner or _default_runner
    plan.path.parent.mkdir(parents=True, exist_ok=True)
    plan.path.write_text(plan.content, encoding="utf-8", newline="")
    for argv, must in plan.post_install:
        if runner(argv) != 0 and must:
            raise RuntimeError(f"command failed: {' '.join(argv)}")


def uninstall(plan: AutostartPlan, runner=None) -> bool:
    runner = runner or _default_runner
    for argv in plan.pre_uninstall:
        runner(argv)
    if plan.path.is_file():
        plan.path.unlink()
        return True
    return False


def status(plan: AutostartPlan) -> dict:
    installed = plan.path.is_file()
    current = installed and plan.path.read_text(encoding="utf-8") == plan.content
    return {"installed": installed, "path": str(plan.path), "current": current}


def detect_system() -> str:
    return {"Windows": "windows", "Darwin": "darwin"}.get(platform.system(), "linux")


def make_plan_for_paths(paths, system=None, home=None, appdata=None, python=None,
                        python_w=None, uid=None, has_systemctl=None) -> AutostartPlan:
    system = system or detect_system()
    python = python or sys.executable
    if python_w is None:
        cand = Path(python).with_name("pythonw.exe")
        python_w = str(cand) if cand.is_file() else python
    if appdata is None:
        appdata = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    if uid is None:
        uid = os.getuid() if hasattr(os, "getuid") else 0
    if has_systemctl is None:
        has_systemctl = shutil.which("systemctl") is not None
    args = watch_args(paths.root, paths.claude_home, paths.exchange_dir, paths.codex_home,
                      paths.watch_log)
    return build_plan(system, home or Path.home(), appdata, python, python_w, args,
                      str(paths.watch_log), uid=uid, has_systemctl=has_systemctl)
```

- [ ] **Step 4: Run the whole suite**

Run: `python -m unittest discover -s tests -v`
Expected: all PASS. If `test_vbs_quotes_every_part_and_runs_hidden` fails on the exact quoting, print `vbs` and make sure each part appears wrapped in doubled quotes inside the outer VBS string; the test pins that contract.

- [ ] **Step 5: Commit**

```bash
git add -A
git commit -m "feat: per-user autostart for the watcher on Windows, macOS and Linux"
```

---

### Task 3: `setup` command and CLI restructure

**Files:**
- Create: `orca_sync/setup_cmd.py`, `tests/test_setup.py`
- Modify: `orca_sync/sync.py` (add `detect_remote`), `orca_sync/cli.py` (**full replacement**)

**Interfaces:**
- Consumes: `init_repo`, `add_project`, `sync_once`, `Project`, `autostart.make_plan_for_paths/install`, `make_logger`.
- Produces: `sync.detect_remote(path) -> str`; `setup_cmd.prerequisites(paths, remote) -> list[tuple[bool, str]]`; `setup_cmd.parse_project(spec) -> tuple[str, str]`; `setup_cmd.run_setup(paths, *, remote="", projects=(), base_dir="", skip_private_check=False, autostart=True, yes=False, out=print, install_autostart=None) -> int`; CLI commands `setup`, `autostart install|uninstall|status`, `watch --log-file`; **CLI extension markers** `# <<handlers>>` and `# <<parsers>>` that later tasks replace with `new code + marker`.

- [ ] **Step 1: Write the failing test** — `tests/test_setup.py`

```python
import subprocess
import tempfile
import unittest
from pathlib import Path
from orca_sync.setup_cmd import parse_project, prerequisites, run_setup
from orca_sync.sync import Paths
from orca_sync.pathmap import Manifest
from tests.helpers import make_remote, write


def remote_files(remote):
    r = subprocess.run(["git", "--git-dir", remote, "ls-tree", "-r", "--name-only", "main"],
                       capture_output=True, text=True)
    return r.stdout.split()


class SetupTests(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.tmp = Path(self._t.name)
        self.addCleanup(self._t.cleanup)
        self.remote = make_remote(self.tmp)
        self.home = self.tmp / "claude"
        self.root = self.tmp / "root"
        self.home.mkdir()
        self.paths = Paths(self.home, self.root, exchange_dir=self.tmp / "ex")
        self.proj = self.tmp / "work" / "app"
        self.proj.mkdir(parents=True)
        self.out = []
        self.installed = []
        write(self.home / "skills/a.md", "v1")

    def run_it(self, **kw):
        kw.setdefault("remote", self.remote)
        kw.setdefault("base_dir", str(self.tmp / "projects"))
        kw.setdefault("skip_private_check", True)
        kw.setdefault("projects", [f"app={self.proj}"])
        kw.setdefault("autostart", False)
        kw.setdefault("yes", False)
        return run_setup(self.paths, out=self.out.append,
                         install_autostart=lambda p: self.installed.append(p) or "autostart done", **kw)

    def test_dry_run_by_default_registers_project_but_pushes_no_files(self):
        self.assertEqual(self.run_it(), 0)
        self.assertTrue(self.paths.device.is_file())
        self.assertEqual([p.id for p in Manifest.load(self.paths.manifest).projects], ["app"])
        files = remote_files(self.remote)
        self.assertIn("projects.json", files)
        self.assertNotIn("files/skills/a.md", files)
        text = "\n".join(self.out)
        self.assertIn("Dry run: would push 1", text)
        self.assertIn("--yes", text)

    def test_yes_syncs_and_installs_autostart(self):
        self.assertEqual(self.run_it(yes=True, autostart=True), 0)
        self.assertIn("files/skills/a.md", remote_files(self.remote))
        self.assertEqual(len(self.installed), 1)
        self.assertIn("autostart done", "\n".join(self.out))

    def test_no_autostart_flag_skips_installer(self):
        self.run_it(autostart=False)
        self.assertEqual(self.installed, [])

    def test_uninitialised_without_remote_is_an_error(self):
        with self.assertRaises(RuntimeError):
            self.run_it(remote="")

    def test_second_run_needs_no_remote(self):
        self.run_it()
        self.out.clear()
        self.assertEqual(self.run_it(remote="", projects=[]), 0)
        self.assertIn("Already initialised.", "\n".join(self.out))

    def test_parse_project(self):
        self.assertEqual(parse_project("app=C:\\work\\app"), ("app", "C:\\work\\app"))
        for bad in ("noequals", "=x", "a b=x", "x="):
            with self.assertRaises(RuntimeError):
                parse_project(bad)

    def test_prerequisites_report_git(self):
        names = [msg for ok, msg in prerequisites(self.paths, "https://github.com/u/r.git")]
        self.assertTrue(any("git" in m for m in names))
        self.assertTrue(any("gh" in m for m in names))
        self.assertFalse(any("gh" in m for ok, m in prerequisites(self.paths, "/some/path")))


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m unittest tests.test_setup -v`
Expected: ImportError.

- [ ] **Step 3: Implement**

Add to `orca_sync/sync.py` (below `add_project`):
```python
def detect_remote(path: str) -> str:
    r = subprocess.run(["git", "-C", path, "remote", "get-url", "origin"],
                       capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else ""
```

`orca_sync/setup_cmd.py`:
```python
"""`orca_sync setup`: prerequisites, init, project registration, dry run, autostart."""
import re
import shutil
import sys

from .pathmap import Project
from .sync import add_project, detect_remote, init_repo, sync_once

_ID_RE = re.compile(r"^[A-Za-z0-9._-]+$")


def prerequisites(paths, remote) -> list:
    checks = [(shutil.which("git") is not None, "git is installed")]
    if remote and "github.com" in remote:
        checks.append((shutil.which("gh") is not None,
                       "gh CLI is installed (used to verify the repo is private)"))
    checks.append((True, f"python: {sys.executable}"))
    checks.append(((paths.exchange / ".stfolder").is_dir(),
                   "Syncthing is sharing the exchange folder (needed for sessions; can be done later)"))
    return checks


def parse_project(spec: str):
    if "=" not in spec:
        raise RuntimeError(f"--project must look like ID=PATH, got {spec!r}")
    pid, path = (s.strip() for s in spec.split("=", 1))
    if not _ID_RE.match(pid) or not path:
        raise RuntimeError(f"--project must look like ID=PATH (ID: letters, digits, . _ -), got {spec!r}")
    return pid, path


def run_setup(paths, *, remote="", projects=(), base_dir="", skip_private_check=False,
              autostart=True, yes=False, out=print, install_autostart=None) -> int:
    out("Checking prerequisites:")
    for ok, msg in prerequisites(paths, remote):
        out(("  [ok]   " if ok else "  [todo] ") + msg)
    if not paths.device.exists():
        if not remote:
            raise RuntimeError("this device is not initialised: pass --remote <private repo URL>")
        init_repo(paths, remote, base_dir, check_private=not skip_private_check)
        out(f"Initialised {paths.root}")
    else:
        out("Already initialised.")
    for spec in projects:
        pid, path = parse_project(spec)
        add_project(paths, Project(pid, detect_remote(path)), path)
        out(f"Registered project {pid} -> {path}")
    rep = sync_once(paths, dry_run=True)
    out(f"Dry run: would push {len(rep.pushed)}, pull {len(rep.pulled)}, "
        f"conflicts {len(rep.conflicts)}, blocked {len(rep.blocked)}")
    for key, why in rep.blocked:
        out(f"  BLOCKED ({', '.join(why)}): {key}")
    if yes:
        rep = sync_once(paths)
        out(f"Synced: pushed {len(rep.pushed)}, pulled {len(rep.pulled)}")
    else:
        out("Nothing was synced. Re-run with --yes to perform the first real sync.")
    if autostart and install_autostart is not None:
        out(install_autostart(paths))
    out("Next: share the exchange folder in Syncthing on every device "
        f"({paths.exchange}), then run `python -m orca_sync doctor`.")
    return 0
```

`orca_sync/cli.py` (**full replacement**):
```python
import argparse
import subprocess
import sys
from pathlib import Path

from . import autostart as autostart_mod
from .agents.spec import load_specs
from .doctor import run_doctor
from .logfile import make_logger
from .pathmap import Project
from .sessions.run import sessions_sync
from .setup_cmd import run_setup
from .sync import Paths, add_project, bootstrap, detect_remote, init_repo, sync_once
from .watch import run_watch

HANDLERS = {}


def handler(name):
    def deco(fn):
        HANDLERS[name] = fn
        return fn
    return deco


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


def _install_autostart(paths) -> str:
    plan = autostart_mod.make_plan_for_paths(paths)
    autostart_mod.install(plan)
    return f"Autostart installed: {plan.path}"


@handler("init")
def cmd_init(paths, a):
    init_repo(paths, a.remote, a.base_dir, check_private=not a.skip_private_check)
    print(f"initialised {paths.root}")


@handler("add-project")
def cmd_add_project(paths, a):
    remote = a.remote or (detect_remote(a.path) if a.path else "")
    add_project(paths, Project(a.id, remote, a.branch), a.path)
    print(f"added {a.id} (remote: {remote or 'none'})")


@handler("sync")
def cmd_sync(paths, a):
    _print_report(sync_once(paths, dry_run=a.dry_run), a.dry_run)


@handler("bootstrap")
def cmd_bootstrap(paths, a):
    cloned = bootstrap(paths)
    print("cloned: " + (", ".join(cloned) or "nothing new"))


@handler("sessions-sync")
def cmd_sessions_sync(paths, a):
    exp, imp = sessions_sync(paths, dry_run=a.dry_run)
    tag = "[dry-run] " if a.dry_run else ""
    print(f"{tag}exported {len(exp.exported)}, created {len(imp.created)}, "
          f"extended {len(imp.extended)}, forked {len(imp.forked)}, "
          f"live-skipped {len(exp.skipped_live) + len(imp.skipped_live)}")
    for name in sorted(set(exp.skipped_unknown) | set(imp.skipped_unknown)):
        print(f"  skipped unregistered project: {name}")


@handler("watch")
def cmd_watch(paths, a):
    log = make_logger(a.log_file) if a.log_file else print
    log("watching (Ctrl+C to stop)")
    try:
        run_watch(paths, interval=a.interval, config_every=a.config_every,
                  with_config=not a.no_config, log=log, lock_path=paths.lock_file)
    except KeyboardInterrupt:
        log("stopped")


@handler("agents")
def cmd_agents(paths, a):
    print("claude: built in (skills, agents, commands, CLAUDE.md, keybindings, memory)")
    for spec in load_specs(paths.root / "agents.json"):
        home = spec.home_path()
        n = sum(1 for _ in spec.iter_rel_files())
        state = f"{n} syncable file(s)" if home.is_dir() else "not installed"
        print(f"{spec.id}: {home} -> {state}")
    print("session sync enabled for: " + ", ".join(paths.session_agents))


@handler("doctor")
def cmd_doctor(paths, a):
    ok = True
    for good, msg in run_doctor(paths):
        print(("[ok]   " if good else "[todo] ") + msg)
        ok = ok and good
    return 0 if ok else 1


@handler("autostart")
def cmd_autostart(paths, a):
    plan = autostart_mod.make_plan_for_paths(paths)
    if a.action == "install":
        autostart_mod.install(plan)
        print(f"installed: {plan.path}")
    elif a.action == "uninstall":
        print(("removed: " if autostart_mod.uninstall(plan) else "not installed: ") + str(plan.path))
    else:
        st = autostart_mod.status(plan)
        print(f"autostart: {'installed' if st['installed'] else 'not installed'}"
              f"{'' if st['current'] or not st['installed'] else ' (out of date: run install)'}"
              f" [{st['path']}]")


@handler("setup")
def cmd_setup(paths, a):
    return run_setup(paths, remote=a.remote or "", projects=a.project or [], base_dir=a.base_dir,
                     skip_private_check=a.skip_private_check, autostart=not a.no_autostart,
                     yes=a.yes, install_autostart=_install_autostart)


# <<handlers>>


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
    p.add_argument("--log-file", default=None)

    sub.add_parser("doctor")
    sub.add_parser("agents")

    p = sub.add_parser("autostart")
    p.add_argument("action", choices=["install", "uninstall", "status"])

    p = sub.add_parser("setup")
    p.add_argument("--remote")
    p.add_argument("--project", action="append", metavar="ID=PATH")
    p.add_argument("--base-dir", default=str(Path.home() / "orca" / "projects"))
    p.add_argument("--skip-private-check", action="store_true")
    p.add_argument("--no-autostart", action="store_true")
    p.add_argument("--yes", action="store_true")

    # <<parsers>>

    a = ap.parse_args(argv)
    try:
        paths = build_paths(a)
        return HANDLERS[a.cmd](paths, a) or 0
    except (RuntimeError, subprocess.CalledProcessError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
```

- [ ] **Step 4: Run the whole suite**

Run: `python -m unittest discover -s tests -v`
Expected: all PASS.

- [ ] **Step 5: Smoke test (throwaway folders; no real autostart entry)**

```bash
cd /c/Users/COMPUTER/orca/projects/orca-sync
S=$(mktemp -d); git init -q --bare -b main "$S/remote.git"; mkdir -p "$S/h/skills" "$S/p/app"; echo "# x" > "$S/h/skills/a.md"
A="--claude-home $S/h --root $S/root --exchange $S/ex --codex-home $S/none"
python -m orca_sync $A setup --remote "$S/remote.git" --skip-private-check --project "app=$S/p/app" --no-autostart
python -m orca_sync $A autostart status
python -m orca_sync $A watch --help | head -3
```
Expected: the checklist, `Initialised`, `Registered project app`, `Dry run: would push 1`, the `--yes` hint, and `autostart: not installed [...]`.

- [ ] **Step 6: Commit**

```bash
git add -A
git commit -m "feat: setup command, autostart CLI, handler-registry CLI"
```

---

### Task 4: `status`

**Files:**
- Create: `orca_sync/status.py`, `tests/test_status.py`
- Modify: `orca_sync/sync.py` (`sync_once` records status), `orca_sync/sessions/run.py` (records status), `orca_sync/watch.py` (records errors), `orca_sync/cli.py` (new handler and parser at the markers)

**Interfaces:**
- Consumes: `lock.is_running`, `autostart.status/make_plan_for_paths`, `Device`, `read_json/write_json` from `sessions.common`.
- Produces: `status.record_config(paths, rep)`, `status.record_sessions(paths, exp, imp)`, `status.record_error(paths, section, message)`, `status.build_status(paths, now=None, autostart_installed=None) -> dict`, `status.needs_attention(info) -> bool`, `status.format_status(info) -> list[str]`, `status.check_pending(paths) -> list[str]`; CLI `status [--check]` (exit 1 when attention is needed).

- [ ] **Step 1: Write the failing test** — `tests/test_status.py`

```python
import tempfile
import time
import unittest
from pathlib import Path
from orca_sync import status
from orca_sync.engine import Report
from orca_sync.lock import acquire_singleton
from orca_sync.pathmap import Device
from orca_sync.sessions.common import write_json
from orca_sync.sessions.export import ExportReport
from orca_sync.sessions.importer import ImportReport
from orca_sync.sync import Paths


class StatusTests(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.tmp = Path(self._t.name)
        self.addCleanup(self._t.cleanup)
        self.paths = Paths(self.tmp / "claude", self.tmp / "root", exchange_dir=self.tmp / "ex")
        self.paths.root.mkdir()
        Device("x", {}, device_id="me").save(self.paths.device)

    def info(self, **kw):
        kw.setdefault("autostart_installed", False)
        return status.build_status(self.paths, **kw)

    def test_fresh_state(self):
        info = self.info()
        self.assertEqual(info["device_id"], "me")
        self.assertFalse(info["watcher_running"])
        self.assertIsNone(info["config"])
        self.assertFalse(status.needs_attention(info))
        text = "\n".join(status.format_status(info))
        self.assertIn("Config sync: never", text)
        self.assertIn("Session sync: never", text)

    def test_records_and_formats(self):
        rep = Report(pushed=["a", "b"], pulled=["c"], conflicts=["k"], blocked=[("s", ["private key"])])
        status.record_config(self.paths, rep)
        status.record_sessions(self.paths, ExportReport(exported=["x"]), ImportReport(created=["y"], forked=["z"]))
        info = self.info()
        self.assertEqual(info["config"]["pushed"], 2)
        self.assertEqual(info["sessions"]["forked"], 1)
        self.assertTrue(status.needs_attention(info))
        text = "\n".join(status.format_status(info))
        self.assertIn("pushed 2, pulled 1", text)
        self.assertIn("BLOCKED", text) if False else self.assertIn("private key", text)

    def test_success_clears_previous_error_and_error_needs_attention(self):
        status.record_error(self.paths, "config", "boom")
        self.assertTrue(status.needs_attention(self.info()))
        status.record_config(self.paths, Report())
        self.assertFalse(status.needs_attention(self.info()))

    def test_conflict_files_need_attention_and_trash_is_counted(self):
        f = self.paths.conflicts / "20260101-000000" / "files" / "skills" / "a.md"
        f.parent.mkdir(parents=True)
        f.write_text("x", encoding="utf-8")
        t = self.paths.trash_dir / "20260101-000000" / "files" / "b.md"
        t.parent.mkdir(parents=True)
        t.write_text("x", encoding="utf-8")
        info = self.info()
        self.assertEqual((info["conflicts"], info["trash"]), (1, 1))
        self.assertTrue(status.needs_attention(info))

    def test_other_devices_listed_with_last_export(self):
        (self.paths.exchange / "me").mkdir(parents=True)
        other = self.paths.exchange / "dev2"
        other.mkdir()
        write_json(other / ".manifest.json", {})
        (self.paths.exchange / ".stfolder").mkdir()
        info = self.info()
        self.assertEqual([d["id"] for d in info["devices"]], ["dev2"])
        self.assertIsNotNone(info["devices"][0]["last_export"])
        self.assertIn("dev2", "\n".join(status.format_status(info)))

    def test_forks_counted_from_import_state(self):
        write_json(self.paths.import_state, {"forks": {"a": "1", "b": "2"}})
        self.assertEqual(self.info()["forks"], 2)

    def test_watcher_running_probe(self):
        with acquire_singleton(self.paths.lock_file):
            self.assertTrue(self.info()["watcher_running"])

    def test_ago_formatting(self):
        self.assertEqual(status._ago(5), "just now")
        self.assertEqual(status._ago(120), "2 min ago")
        self.assertEqual(status._ago(7200), "2 h ago")
        self.assertEqual(status._ago(3 * 86400), "3 d ago")


if __name__ == "__main__":
    unittest.main()
```
Fix before running: in `test_records_and_formats`, replace the odd last line with the plain assertion `self.assertIn("private key", text)`.

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m unittest tests.test_status -v`
Expected: ImportError.

- [ ] **Step 3: Implement** — `orca_sync/status.py`

```python
"""status.json bookkeeping and the `status` report."""
import time
from pathlib import Path

from .sessions.common import read_json, write_json


def _load(paths) -> dict:
    return read_json(paths.status_file)


def _save(paths, data: dict) -> None:
    write_json(paths.status_file, data)


def record_config(paths, rep) -> None:
    data = _load(paths)
    data["config"] = {
        "at": time.time(), "pushed": len(rep.pushed), "pulled": len(rep.pulled),
        "deleted": len(getattr(rep, "deleted", [])), "trashed": len(getattr(rep, "trashed", [])),
        "conflicts": len(rep.conflicts),
        "blocked": [[k, list(w)] for k, w in rep.blocked], "error": ""}
    _save(paths, data)


def record_sessions(paths, exp, imp) -> None:
    data = _load(paths)
    data["sessions"] = {
        "at": time.time(), "exported": len(exp.exported), "created": len(imp.created),
        "extended": len(imp.extended), "forked": len(imp.forked), "error": ""}
    _save(paths, data)


def record_error(paths, section: str, message: str) -> None:
    data = _load(paths)
    data[section] = {**data.get(section, {}), "error": message, "error_at": time.time()}
    _save(paths, data)


def _count_files(root) -> int:
    root = Path(root)
    return sum(1 for p in root.rglob("*") if p.is_file()) if root.is_dir() else 0


def build_status(paths, now=None, autostart_installed=None) -> dict:
    from . import autostart
    from .lock import is_running
    from .pathmap import Device
    now = time.time() if now is None else now
    data = _load(paths)
    device_id = Device.load(paths.device).device_id if paths.device.is_file() else ""
    if autostart_installed is None:
        autostart_installed = autostart.status(autostart.make_plan_for_paths(paths))["installed"]
    devices = []
    ex = paths.exchange
    if ex.is_dir():
        for d in sorted(ex.iterdir()):
            if d.is_dir() and not d.name.startswith(".") and d.name != device_id:
                man = d / ".manifest.json"
                devices.append({"id": d.name,
                                "last_export": man.stat().st_mtime if man.is_file() else None})
    return {"now": now, "device_id": device_id,
            "watcher_running": is_running(paths.lock_file),
            "autostart_installed": bool(autostart_installed),
            "config": data.get("config"), "sessions": data.get("sessions"),
            "devices": devices, "conflicts": _count_files(paths.conflicts),
            "forks": len(read_json(paths.import_state).get("forks", {})),
            "trash": _count_files(paths.trash_dir)}


def needs_attention(info: dict) -> bool:
    cfg, ses = info.get("config") or {}, info.get("sessions") or {}
    return bool(cfg.get("error") or ses.get("error") or cfg.get("blocked") or info.get("conflicts"))


def _ago(seconds: float) -> str:
    if seconds < 60:
        return "just now"
    if seconds < 3600:
        return f"{int(seconds // 60)} min ago"
    if seconds < 86400:
        return f"{int(seconds // 3600)} h ago"
    return f"{int(seconds // 86400)} d ago"


def format_status(info: dict) -> list:
    now = info["now"]
    cfg, ses = info.get("config"), info.get("sessions")
    lines = [f"Device: {info['device_id'] or '(not initialised)'}",
             f"Watcher: {'running' if info['watcher_running'] else 'not running'}",
             f"Autostart: {'installed' if info['autostart_installed'] else 'not installed'}"]
    if cfg:
        lines.append(f"Config sync: {_ago(now - cfg['at'])} (pushed {cfg['pushed']}, pulled {cfg['pulled']}, "
                     f"deleted {cfg.get('deleted', 0)}, trashed {cfg.get('trashed', 0)}, "
                     f"conflicts {cfg['conflicts']})")
    else:
        lines.append("Config sync: never")
    if ses and "at" in ses:
        lines.append(f"Session sync: {_ago(now - ses['at'])} (exported {ses['exported']}, "
                     f"created {ses['created']}, extended {ses['extended']}, forked {ses['forked']})")
    else:
        lines.append("Session sync: never")
    if info["devices"]:
        for d in info["devices"]:
            seen = _ago(now - d["last_export"]) if d["last_export"] else "never exported"
            lines.append(f"Other device {d['id']}: last export {seen}")
    else:
        lines.append("Other devices: none seen in the exchange folder")
    todo = []
    for section, label in ((cfg, "config sync"), (ses, "session sync")):
        if section and section.get("error"):
            todo.append(f"{label} error: {section['error']}")
    for key, why in (cfg or {}).get("blocked", []):
        todo.append(f"blocked ({', '.join(why)}): {key}")
    if info["conflicts"]:
        todo.append(f"{info['conflicts']} saved conflict copy/copies (run `conflicts list`)")
    if todo:
        lines.append("Needs attention:")
        lines += [f"  - {t}" for t in todo]
    lines.append(f"Info: {info['forks']} forked session(s), {info['trash']} file(s) in trash")
    return lines


def check_pending(paths) -> list:
    from .sessions.run import sessions_sync
    from .sync import sync_once
    rep = sync_once(paths, dry_run=True)
    exp, imp = sessions_sync(paths, dry_run=True)
    return [f"Pending config: push {len(rep.pushed)}, pull {len(rep.pulled)}, "
            f"delete {len(getattr(rep, 'deleted', []))}, trash {len(getattr(rep, 'trashed', []))}",
            f"Pending sessions: export {len(exp.exported)}, import {len(imp.created) + len(imp.extended) + len(imp.forked)}"]
```

Hook recording in:
- `orca_sync/sync.py`: add `from . import status` to the imports; in `sync_once`, change `engine.save_state()` / `return report` to:
```python
        engine.save_state()
        status.record_config(paths, report)
        return report
```
- `orca_sync/sessions/run.py`: add `from .. import status` and before `return exp, imp`:
```python
    if not dry_run:
        status.record_sessions(paths, exp, imp)
```
- `orca_sync/watch.py`: add `from . import status` and, in the two `except Exception as e:` blocks, add as the second statement `status.record_error(paths, "config", str(e))` and `status.record_error(paths, "sessions", str(e))` respectively.

CLI (replace each marker with `new code + marker`):
- handler:
```python
@handler("status")
def cmd_status(paths, a):
    from . import status
    info = status.build_status(paths)
    for line in status.format_status(info):
        print(line)
    if a.check:
        for line in status.check_pending(paths):
            print(line)
    return 1 if status.needs_attention(info) else 0


# <<handlers>>
```
- parser:
```python
    p = sub.add_parser("status")
    p.add_argument("--check", action="store_true", help="also run dry-runs and show pending work")

    # <<parsers>>
```

- [ ] **Step 4: Run the whole suite**

Run: `python -m unittest discover -s tests -v`
Expected: all PASS.

- [ ] **Step 5: Commit**

```bash
git add -A
git commit -m "feat: status command and status.json recording"
```

---

### Task 5: Conflict review (`conflicts list|diff|restore|clear`)

**Files:**
- Create: `orca_sync/stamped.py`, `orca_sync/conflicts.py`, `tests/test_conflicts.py`
- Modify: `orca_sync/engine.py` (public `key_to_path`, new conflict-copy layout), `orca_sync/sync.py` (`build_engine`), `orca_sync/cli.py` (markers)

**Interfaces:**
- Produces:
  - `stamped.Entry(stamp, key, path)`; `stamped.list_entries(root) -> list[Entry]` (newest stamp first); `stamped.find(entries, key, at=None) -> Entry` (`RuntimeError` if none); `stamped.purge(root, older_than_days=None, now=None) -> int` (files removed; `None` removes everything); stamp format `%Y%m%d-%H%M%S` (a suffix after the first 15 characters is allowed).
  - `Engine.key_to_path(key) -> Path | None` (renamed from the private method); conflict copies are written to `conflicts/<stamp>/<key>`.
  - `sync.build_engine(paths) -> Engine`.
  - `conflicts.list_entries(paths) -> list[Entry]`, `conflicts.differs(paths, entry) -> bool`, `conflicts.diff(paths, key, at=None) -> str`, `conflicts.restore(paths, key, at=None, now=None) -> Path`, `conflicts.clear(paths, older_than_days=None, now=None) -> int`.

- [ ] **Step 1: Write the failing test** — `tests/test_conflicts.py`

```python
import tempfile
import time
import unittest
from pathlib import Path
from orca_sync import conflicts, stamped
from orca_sync.pathmap import Device, Manifest
from orca_sync.sync import Paths
from tests.helpers import write


class StampedTests(unittest.TestCase):
    def test_list_find_purge(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            write(root / "20260101-000000" / "files" / "a.md", "old")
            write(root / "20260301-000000" / "files" / "a.md", "new")
            write(root / "20260301-000000-before-restore" / "files" / "b.md", "b")
            entries = stamped.list_entries(root)
            self.assertEqual([e.stamp for e in entries][:2], ["20260301-000000-before-restore", "20260301-000000"])
            self.assertEqual(stamped.find(entries, "files/a.md").stamp, "20260301-000000")
            self.assertEqual(stamped.find(entries, "files/a.md", "20260101-000000").path.read_text(), "old")
            with self.assertRaises(RuntimeError):
                stamped.find(entries, "files/zzz.md")
            now = time.mktime(time.strptime("20260310-000000", "%Y%m%d-%H%M%S"))
            self.assertEqual(stamped.purge(root, older_than_days=30, now=now), 1)   # only January
            self.assertEqual(len(stamped.list_entries(root)), 2)
            self.assertEqual(stamped.purge(root), 2)
            self.assertEqual(stamped.list_entries(root), [])


class ConflictsTests(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.tmp = Path(self._t.name)
        self.addCleanup(self._t.cleanup)
        self.paths = Paths(self.tmp / "claude", self.tmp / "root")
        (self.paths.repo).mkdir(parents=True)
        Device("x", {}, device_id="me").save(self.paths.device)
        Manifest([]).save(self.paths.manifest)
        write(self.paths.claude_home / "skills" / "a.md", "line1\nlocal\n")
        write(self.paths.conflicts / "20260101-000000" / "files" / "skills" / "a.md", "line1\nremote\n")

    def test_list_marks_differences(self):
        entries = conflicts.list_entries(self.paths)
        self.assertEqual([(e.stamp, e.key) for e in entries], [("20260101-000000", "files/skills/a.md")])
        self.assertTrue(conflicts.differs(self.paths, entries[0]))

    def test_diff_shows_both_sides(self):
        out = conflicts.diff(self.paths, "files/skills/a.md")
        self.assertIn("-remote", out)
        self.assertIn("+local", out)

    def test_restore_backs_up_current_file_and_is_undoable(self):
        path = conflicts.restore(self.paths, "files/skills/a.md", now=time.mktime(time.strptime("20260202-101010", "%Y%m%d-%H%M%S")))
        self.assertEqual(path.read_text(), "line1\nremote\n")
        backups = [e for e in conflicts.list_entries(self.paths) if e.stamp.endswith("-before-restore")]
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].path.read_text(), "line1\nlocal\n")

    def test_restore_creates_file_when_local_is_missing(self):
        write(self.paths.conflicts / "20260101-000000" / "files" / "skills" / "new.md", "x")
        path = conflicts.restore(self.paths, "files/skills/new.md")
        self.assertEqual(path.read_text(), "x")

    def test_unknown_key_and_unmappable_key(self):
        with self.assertRaises(RuntimeError):
            conflicts.diff(self.paths, "files/skills/none.md")
        write(self.paths.conflicts / "20260101-000000" / "weird" / "x", "x")
        with self.assertRaises(RuntimeError):
            conflicts.restore(self.paths, "weird/x")

    def test_clear(self):
        self.assertEqual(conflicts.clear(self.paths), 1)
        self.assertEqual(conflicts.list_entries(self.paths), [])


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m unittest tests.test_conflicts -v`
Expected: ImportError.

- [ ] **Step 3: Implement**

`orca_sync/stamped.py`:
```python
"""Timestamped entry store: <root>/<YYYYmmdd-HHMMSS[-suffix]>/<key>. Shared by conflicts and trash."""
import shutil
import time
from dataclasses import dataclass
from pathlib import Path

STAMP_FORMAT = "%Y%m%d-%H%M%S"


@dataclass
class Entry:
    stamp: str
    key: str
    path: Path


def _parse(stamp: str):
    try:
        return time.mktime(time.strptime(stamp[:15], STAMP_FORMAT))
    except ValueError:
        return None


def list_entries(root) -> list:
    root = Path(root)
    out = []
    if not root.is_dir():
        return out
    for sd in sorted((d for d in root.iterdir() if d.is_dir()), key=lambda d: d.name, reverse=True):
        for f in sorted(p for p in sd.rglob("*") if p.is_file()):
            out.append(Entry(sd.name, f.relative_to(sd).as_posix(), f))
    return out


def find(entries, key: str, at=None) -> Entry:
    for e in entries:
        if e.key == key and (at is None or e.stamp == at):
            return e
    raise RuntimeError(f"no saved copy of {key}" + (f" at {at}" if at else ""))


def purge(root, older_than_days=None, now=None) -> int:
    root = Path(root)
    now = time.time() if now is None else now
    removed = 0
    if not root.is_dir():
        return 0
    for sd in [d for d in root.iterdir() if d.is_dir()]:
        if older_than_days is not None:
            ts = _parse(sd.name)
            if ts is None or now - ts < older_than_days * 86400:
                continue
        removed += sum(1 for p in sd.rglob("*") if p.is_file())
        shutil.rmtree(sd)
    return removed
```

`orca_sync/conflicts.py`:
```python
"""Review, diff, restore and clear saved conflict copies."""
import difflib
import shutil
import time
from pathlib import Path

from . import stamped


def list_entries(paths) -> list:
    return stamped.list_entries(paths.conflicts)


def _local_path(paths, key: str) -> Path:
    from .sync import build_engine
    local = build_engine(paths).key_to_path(key)
    if local is None:
        raise RuntimeError(f"cannot map {key} to a local file on this device")
    return local


def differs(paths, entry) -> bool:
    try:
        local = _local_path(paths, entry.key)
    except RuntimeError:
        return True
    return not local.is_file() or local.read_bytes() != entry.path.read_bytes()


def diff(paths, key: str, at=None) -> str:
    entry = stamped.find(list_entries(paths), key, at)
    local = _local_path(paths, key)
    saved = entry.path.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
    current = (local.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
               if local.is_file() else [])
    return "".join(difflib.unified_diff(saved, current, fromfile=f"conflict {entry.stamp}",
                                        tofile="local (current)"))


def restore(paths, key: str, at=None, now=None) -> Path:
    entry = stamped.find(list_entries(paths), key, at)
    local = _local_path(paths, key)
    now = time.time() if now is None else now
    if local.is_file():
        backup = (paths.conflicts / (time.strftime(stamped.STAMP_FORMAT, time.localtime(now))
                                     + "-before-restore") / key)
        backup.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(local, backup)
    local.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(entry.path, local)
    return local


def clear(paths, older_than_days=None, now=None) -> int:
    return stamped.purge(paths.conflicts, older_than_days, now)
```

`orca_sync/engine.py`:
- rename the private method everywhere: run `sed -i 's/_key_to_path/key_to_path/g' orca_sync/engine.py`;
- change the conflict destination from
  `dest = self.conflicts_dir / key.replace("/", "__") / time.strftime("%Y%m%d-%H%M%S")`
  to
  `dest = self.conflicts_dir / time.strftime("%Y%m%d-%H%M%S") / key`.

`orca_sync/sync.py` — add above `sync_once` and use it inside:
```python
def build_engine(paths: Paths) -> Engine:
    mapper = PathMapper(Manifest.load(paths.manifest), Device.load(paths.device))
    return Engine(paths.claude_home, paths.repo, paths.state, paths.conflicts, mapper,
                  agents=paths.agents)
```
In `sync_once`, replace the two statements that build `mapper` and `engine` with `engine = build_engine(paths)`.

CLI (replace markers with `new code + marker`):
```python
@handler("conflicts")
def cmd_conflicts(paths, a):
    from . import conflicts
    if a.action == "list":
        entries = conflicts.list_entries(paths)
        for e in entries:
            flag = "differs" if conflicts.differs(paths, e) else "same as local"
            print(f"{e.stamp}  {e.key}  [{flag}]")
        print(f"{len(entries)} saved conflict copy/copies")
    elif a.action == "diff":
        _need_key(a)
        print(conflicts.diff(paths, a.key, a.at) or "(no differences)")
    elif a.action == "restore":
        _need_key(a)
        print(f"restored {conflicts.restore(paths, a.key, a.at)} (previous file saved as a conflict copy)")
    else:
        print(f"removed {conflicts.clear(paths, a.older_than)} file(s)")


def _need_key(a):
    if not a.key:
        raise RuntimeError(f"`{a.cmd} {a.action}` needs a KEY (see `{a.cmd} list`)")


# <<handlers>>
```
```python
    p = sub.add_parser("conflicts")
    p.add_argument("action", choices=["list", "diff", "restore", "clear"])
    p.add_argument("key", nargs="?")
    p.add_argument("--at")
    p.add_argument("--older-than", type=int, dest="older_than")

    # <<parsers>>
```

- [ ] **Step 4: Run the whole suite**

Run: `python -m unittest discover -s tests -v`
Expected: all PASS, in particular `test_conflict_local_wins_and_repo_version_saved` (it reads any saved file under `conflicts/`) and the two-device `test_conflict_local_wins_and_other_device_converges`.

- [ ] **Step 5: Commit**

```bash
git add -A
git commit -m "feat: conflicts list/diff/restore/clear with timestamp-first layout"
```

---

### Task 6: Safe deletions in the engine

**Files:**
- Modify (**full replacement**): `orca_sync/engine.py` (includes the Task 5 changes)
- Modify: `orca_sync/sync.py` (`build_engine`, `sync_once`)
- Create: `tests/test_engine_deletions.py`, `tests/test_deletions_sync.py`

**Interfaces:**
- Produces: `Report.deleted: list[str]`, `Report.trashed: list[str]`; `Engine(claude_home, repo_dir, state_path, conflicts_dir, mapper, agents=(), trash_dir=None, allow_mass_delete=False)`; `build_engine(paths, allow_mass_delete=False)`; `sync_once(paths, dry_run=False, allow_mass_delete=False)`. Trash layout: `trash/<stamp>/<key>`.

- [ ] **Step 1: Write the failing tests**

`tests/test_engine_deletions.py`:
```python
import tempfile
import unittest
from pathlib import Path
from orca_sync.engine import Engine
from orca_sync.pathmap import Device, Manifest, PathMapper
from tests.helpers import write


class DeletionTests(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.tmp = Path(self._t.name)
        self.addCleanup(self._t.cleanup)
        self.home, self.repo, self.trash = self.tmp / "claude", self.tmp / "repo", self.tmp / "trash"
        self.home.mkdir()
        self.repo.mkdir()
        self.mapper = PathMapper(Manifest([]), Device("x"))

    def engine(self, with_trash=True, **kw):
        return Engine(self.home, self.repo, self.tmp / "state.json", self.tmp / "conflicts",
                      self.mapper, trash_dir=self.trash if with_trash else None, **kw)

    def synced(self, rel="skills/a.md", text="v1"):
        write(self.home / rel, text)
        e = self.engine()
        e.run()
        e.save_state()

    def test_local_deletion_is_propagated_to_repo(self):
        self.synced()
        (self.home / "skills/a.md").unlink()
        e = self.engine()
        rep = e.run()
        e.save_state()
        self.assertEqual(rep.deleted, ["files/skills/a.md"])
        self.assertFalse((self.repo / "files/skills/a.md").exists())
        rep2 = self.engine().run()
        self.assertEqual((rep2.deleted, rep2.pulled, rep2.pushed), ([], [], []))

    def test_local_deletion_loses_to_a_newer_remote_edit(self):
        self.synced()
        (self.home / "skills/a.md").unlink()
        write(self.repo / "files/skills/a.md", "remote edit")
        rep = self.engine().run()
        self.assertEqual((rep.deleted, rep.pulled), ([], ["files/skills/a.md"]))
        self.assertEqual((self.home / "skills/a.md").read_text(), "remote edit")

    def test_remote_deletion_moves_local_file_to_trash(self):
        self.synced()
        (self.repo / "files/skills/a.md").unlink()
        e = self.engine()
        rep = e.run()
        e.save_state()
        self.assertEqual(rep.trashed, ["files/skills/a.md"])
        self.assertFalse((self.home / "skills/a.md").exists())
        saved = list(self.trash.rglob("a.md"))
        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0].read_text(), "v1")
        self.assertEqual(saved[0].relative_to(self.trash).parts[1:], ("files", "skills", "a.md"))
        self.assertEqual(self.engine().run().trashed, [])

    def test_remote_deletion_loses_to_a_local_edit(self):
        self.synced()
        (self.repo / "files/skills/a.md").unlink()
        write(self.home / "skills/a.md", "my edit")
        rep = self.engine().run()
        self.assertEqual((rep.trashed, rep.pushed), ([], ["files/skills/a.md"]))
        self.assertEqual((self.repo / "files/skills/a.md").read_text(), "my edit")

    def test_new_local_file_is_pushed_not_trashed(self):
        write(self.home / "skills/new.md", "x")
        rep = self.engine().run()
        self.assertEqual((rep.pushed, rep.trashed), (["files/skills/new.md"], []))

    def test_without_trash_dir_nothing_is_ever_deleted(self):
        self.synced()
        (self.home / "skills/a.md").unlink()
        rep = self.engine(with_trash=False).run()
        self.assertEqual((rep.deleted, rep.pulled), ([], ["files/skills/a.md"]))
        self.assertTrue((self.home / "skills/a.md").exists())

    def test_missing_home_folder_derives_no_deletions(self):
        self.synced()
        import shutil
        shutil.rmtree(self.home)
        rep = self.engine().run()
        self.assertEqual(rep.deleted, [])
        self.assertTrue((self.repo / "files/skills/a.md").exists())

    def test_mass_deletion_is_blocked_unless_allowed(self):
        for i in range(12):
            write(self.home / f"skills/f{i}.md", str(i))
        e = self.engine()
        e.run()
        e.save_state()
        for i in range(12):
            (self.home / f"skills/f{i}.md").unlink()
        rep = self.engine().run()
        self.assertEqual(rep.deleted, [])
        self.assertEqual(len(rep.blocked), 1)
        self.assertIn("mass deletion blocked: 12", rep.blocked[0][1][0])
        self.assertEqual(len(list((self.repo / "files/skills").glob("*.md"))), 12)
        rep2 = self.engine(allow_mass_delete=True).run()
        self.assertEqual(len(rep2.deleted), 12)

    def test_dry_run_reports_without_touching(self):
        self.synced()
        (self.repo / "files/skills/a.md").unlink()
        rep = self.engine().run(dry_run=True)
        self.assertEqual(rep.trashed, ["files/skills/a.md"])
        self.assertTrue((self.home / "skills/a.md").exists())
        self.assertFalse(self.trash.exists())

    def test_stale_state_entries_are_forgotten(self):
        self.synced()
        (self.home / "skills/a.md").unlink()
        (self.repo / "files/skills/a.md").unlink()
        e = self.engine()
        e.run()
        e.save_state()
        import json
        self.assertEqual(json.loads((self.tmp / "state.json").read_text()), {})


if __name__ == "__main__":
    unittest.main()
```

`tests/test_deletions_sync.py`:
```python
import tempfile
import unittest
from pathlib import Path
from orca_sync.sync import sync_once
from tests.helpers import make_device, make_remote, write


class TwoDeviceDeletionTests(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.tmp = Path(self._t.name)
        self.addCleanup(self._t.cleanup)
        remote = make_remote(self.tmp)
        self.a = make_device(self.tmp, "a", remote)
        self.b = make_device(self.tmp, "b", remote)
        write(self.a.claude_home / "skills/x.md", "v1")
        sync_once(self.a)
        sync_once(self.b)

    def test_delete_on_a_reaches_b_through_trash(self):
        (self.a.claude_home / "skills/x.md").unlink()
        rep = sync_once(self.a)
        self.assertEqual(rep.deleted, ["files/skills/x.md"])
        rep_b = sync_once(self.b)
        self.assertEqual(rep_b.trashed, ["files/skills/x.md"])
        self.assertFalse((self.b.claude_home / "skills/x.md").exists())
        saved = list(self.b.trash_dir.rglob("x.md"))
        self.assertEqual([p.read_text() for p in saved], ["v1"])

    def test_edit_beats_delete_in_both_directions(self):
        (self.a.claude_home / "skills/x.md").unlink()
        write(self.b.claude_home / "skills/x.md", "edited on b")
        sync_once(self.a)                       # deletion reaches the remote
        sync_once(self.b)                       # b's edit wins and is pushed back
        sync_once(self.a)
        self.assertEqual((self.a.claude_home / "skills/x.md").read_text(), "edited on b")

    def test_mass_deletion_guard_and_override(self):
        for i in range(12):
            write(self.a.claude_home / f"skills/m{i}.md", str(i))
        sync_once(self.a)
        for i in range(12):
            (self.a.claude_home / f"skills/m{i}.md").unlink()
        rep = sync_once(self.a)
        self.assertEqual(rep.deleted, [])
        self.assertTrue(any("mass deletion" in w for _, why in rep.blocked for w in why))
        rep = sync_once(self.a, allow_mass_delete=True)
        self.assertEqual(len(rep.deleted), 12)


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m unittest tests.test_engine_deletions tests.test_deletions_sync -v`
Expected: failures (`Engine` has no `trash_dir`, `Report` has no `deleted`).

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
    deleted: list = field(default_factory=list)
    trashed: list = field(default_factory=list)


class Engine:
    def __init__(self, claude_home: Path, repo_dir: Path, state_path: Path,
                 conflicts_dir: Path, mapper: PathMapper, agents=(),
                 trash_dir=None, allow_mass_delete: bool = False):
        self.home = Path(claude_home)
        self.repo = Path(repo_dir)
        self.state_path = Path(state_path)
        self.conflicts_dir = Path(conflicts_dir)
        self.mapper = mapper
        self.agents = list(agents)
        self.trash_dir = Path(trash_dir) if trash_dir is not None else None
        self.allow_mass_delete = allow_mass_delete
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
            r, b = sha(repo_path), state.get(key)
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
                if not dry_run:
                    dest = self.conflicts_dir / time.strftime("%Y%m%d-%H%M%S") / key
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
```

`orca_sync/sync.py`: update `build_engine` and `sync_once`:
```python
def build_engine(paths: Paths, allow_mass_delete: bool = False) -> Engine:
    mapper = PathMapper(Manifest.load(paths.manifest), Device.load(paths.device))
    return Engine(paths.claude_home, paths.repo, paths.state, paths.conflicts, mapper,
                  agents=paths.agents, trash_dir=paths.trash_dir,
                  allow_mass_delete=allow_mass_delete)
```
In `sync_once(paths, dry_run=False, allow_mass_delete=False)` use `engine = build_engine(paths, allow_mass_delete)`.

- [ ] **Step 4: Run the whole suite**

Run: `python -m unittest discover -s tests -v`
Expected: all PASS (existing tests never create a trash directory unless a sync deletes something; `make_device` uses `sync_once`, which now passes `trash_dir`, but no existing test deletes a synced file).

- [ ] **Step 5: Commit**

```bash
git add -A
git commit -m "feat: safe deletions with trash, mass-deletion guard and edit-beats-delete"
```

---

### Task 7: Trash commands, auto-purge, CLI flags, README, final checks

**Files:**
- Create: `orca_sync/trash.py`, `tests/test_trash.py`
- Modify: `orca_sync/sync.py` (auto-purge), `orca_sync/cli.py` (`trash` command, `sync --allow-mass-delete`, report text), `README.md`

**Interfaces:**
- Produces: `trash.list_entries(paths)`, `trash.restore(paths, key, at=None) -> Path`, `trash.purge(paths, older_than_days=None, now=None) -> int`; `TRASH_KEEP_DAYS = 30` in `sync.py` and a purge after each real config sync.

- [ ] **Step 1: Write the failing test** — `tests/test_trash.py`

```python
import tempfile
import time
import unittest
from pathlib import Path
from orca_sync import trash
from orca_sync.pathmap import Device, Manifest
from orca_sync.sync import Paths, sync_once
from tests.helpers import make_device, make_remote, write


class TrashTests(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.tmp = Path(self._t.name)
        self.addCleanup(self._t.cleanup)
        self.paths = Paths(self.tmp / "claude", self.tmp / "root")
        self.paths.repo.mkdir(parents=True)
        Device("x", {}, device_id="me").save(self.paths.device)
        Manifest([]).save(self.paths.manifest)
        write(self.paths.trash_dir / "20260101-000000" / "files" / "skills" / "a.md", "old")

    def test_list_and_restore(self):
        self.assertEqual([e.key for e in trash.list_entries(self.paths)], ["files/skills/a.md"])
        path = trash.restore(self.paths, "files/skills/a.md")
        self.assertEqual(path.read_text(), "old")
        self.assertEqual(trash.list_entries(self.paths), [])

    def test_restore_refuses_to_overwrite(self):
        write(self.paths.claude_home / "skills" / "a.md", "current")
        with self.assertRaises(RuntimeError):
            trash.restore(self.paths, "files/skills/a.md")
        self.assertEqual((self.paths.claude_home / "skills" / "a.md").read_text(), "current")

    def test_purge_by_age(self):
        now = time.mktime(time.strptime("20260301-000000", "%Y%m%d-%H%M%S"))
        self.assertEqual(trash.purge(self.paths, older_than_days=30, now=now), 1)
        self.assertEqual(trash.list_entries(self.paths), [])


class RestoreRoundTripTests(unittest.TestCase):
    def test_restored_file_is_republished_by_next_sync(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            remote = make_remote(tmp)
            a, b = make_device(tmp, "a", remote), make_device(tmp, "b", remote)
            write(a.claude_home / "skills/x.md", "v1")
            sync_once(a); sync_once(b)
            (a.claude_home / "skills/x.md").unlink()
            sync_once(a); sync_once(b)                    # lands in b's trash
            trash.restore(b, "files/skills/x.md")
            sync_once(b); sync_once(a)
            self.assertEqual((a.claude_home / "skills/x.md").read_text(), "v1")

    def test_old_trash_is_purged_after_a_real_sync(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            a = make_device(tmp, "a", make_remote(tmp))
            write(a.trash_dir / "20200101-000000" / "files" / "old.md", "x")
            sync_once(a)
            self.assertEqual(trash.list_entries(a), [])


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m unittest tests.test_trash -v`
Expected: ImportError.

- [ ] **Step 3: Implement**

`orca_sync/trash.py`:
```python
"""Files moved aside by deletions that arrived from other devices."""
import shutil

from . import stamped


def list_entries(paths) -> list:
    return stamped.list_entries(paths.trash_dir)


def restore(paths, key: str, at=None):
    from .sync import build_engine
    entry = stamped.find(list_entries(paths), key, at)
    local = build_engine(paths).key_to_path(key)
    if local is None:
        raise RuntimeError(f"cannot map {key} to a local file on this device")
    if local.exists():
        raise RuntimeError(f"{local} already exists; move or delete it first")
    local.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(entry.path), str(local))
    return local


def purge(paths, older_than_days=None, now=None) -> int:
    return stamped.purge(paths.trash_dir, older_than_days, now)
```

`orca_sync/sync.py`: add `from . import trash` next to the other imports (the import of `build_engine` inside `trash` is function-local, so there is no cycle), define `TRASH_KEEP_DAYS = 30` near `BRANCH`, and in `sync_once` after `status.record_config(paths, report)` add:
```python
        try:
            trash.purge(paths, older_than_days=TRASH_KEEP_DAYS)
        except OSError:
            pass
```

CLI edits:
- `sync` handler and report. Replace `cmd_sync` and `_print_report` with:
```python
def _print_report(rep, dry_run: bool) -> None:
    tag = "[dry-run] " if dry_run else ""
    print(f"{tag}pushed {len(rep.pushed)}, pulled {len(rep.pulled)}, "
          f"deleted {len(rep.deleted)}, trashed {len(rep.trashed)}, "
          f"conflicts {len(rep.conflicts)}, blocked {len(rep.blocked)}")
    for key in rep.conflicts:
        print(f"  conflict (local kept, other version saved to conflicts dir): {key}")
    for key in rep.deleted:
        print(f"  deleted from the sync repo (you deleted it here): {key}")
    for key in rep.trashed:
        print(f"  moved to trash (deleted on another device): {key}")
    for key, why in rep.blocked:
        print(f"  BLOCKED ({', '.join(why)}): {key}")
```
```python
@handler("sync")
def cmd_sync(paths, a):
    _print_report(sync_once(paths, dry_run=a.dry_run, allow_mass_delete=a.allow_mass_delete), a.dry_run)
```
and in the `sync` parser add `p.add_argument("--allow-mass-delete", action="store_true")`.
- `trash` command (replace markers with `new code + marker`):
```python
@handler("trash")
def cmd_trash(paths, a):
    from . import trash
    if a.action == "list":
        entries = trash.list_entries(paths)
        for e in entries:
            print(f"{e.stamp}  {e.key}")
        print(f"{len(entries)} file(s) in trash")
    elif a.action == "restore":
        _need_key(a)
        print(f"restored {trash.restore(paths, a.key, a.at)} (the next sync republishes it)")
    else:
        print(f"removed {trash.purge(paths, a.older_than)} file(s)")


# <<handlers>>
```
```python
    p = sub.add_parser("trash")
    p.add_argument("action", choices=["list", "restore", "purge"])
    p.add_argument("key", nargs="?")
    p.add_argument("--at")
    p.add_argument("--older-than", type=int, dest="older_than")

    # <<parsers>>
```

README — add before "## Cross-OS notes":
````markdown
## Setup, autostart and status
```
python -m orca_sync setup --remote https://github.com/<you>/orca-sync-config.git --project myapp=C:\path\to\myapp
python -m orca_sync setup ... --yes            # perform the first real sync and install autostart
python -m orca_sync autostart status|install|uninstall
python -m orca_sync status [--check]
```
`setup` is a dry run until you pass `--yes`. Autostart needs no admin rights: a hidden launcher in the
Windows Startup folder, a LaunchAgent on macOS, a systemd user unit (or XDG autostart) on Linux. The watcher
holds a lock, so only one copy runs, and logs to `~/.orca-sync/watch.log`.

## Conflicts, deletions and trash
- When both devices change the same file, your local version wins; the other version is saved under
  `~/.orca-sync/conflicts/<time>/...`. Review with `conflicts list|diff KEY|restore KEY|clear`.
- Deleting a file on one device deletes it on the others, with safeguards: an edit always beats a deletion, files
  deleted by another device are moved to `~/.orca-sync/trash` (kept 30 days; `trash list|restore KEY|purge`),
  nothing is deleted if an agent's folder is missing, and more than `max(10, 20% of tracked files)` deletions in one
  run are blocked unless you pass `sync --allow-mass-delete`. Files you delete yourself stay recoverable from the
  sync repo's git history.
````

- [ ] **Step 4: Run the whole suite**

Run: `python -m unittest discover -s tests -v`
Expected: all PASS.

- [ ] **Step 5: Manual checks on this machine (real, then restore the original state)**

1. Read-only commands against the real root: `python -m orca_sync status`, `python -m orca_sync conflicts list`, `python -m orca_sync trash list`, `python -m orca_sync sync --dry-run`. Review the output; `sync --dry-run` must report `deleted 0, trashed 0` unless you know of real deletions.
2. Windows autostart round trip (creates then removes one file in the Startup folder; the watcher is **not** started):
```bash
ls "$APPDATA/Microsoft/Windows/Start Menu/Programs/Startup" | wc -l      # note the count
python -m orca_sync autostart install
python -m orca_sync autostart status
cat "$APPDATA/Microsoft/Windows/Start Menu/Programs/Startup/orca-sync.vbs"
python -m orca_sync autostart uninstall
ls "$APPDATA/Microsoft/Windows/Start Menu/Programs/Startup" | wc -l      # must equal the first count
```
Expected: `installed`, `autostart: installed [...]`, a one-line VBS that runs `pythonw.exe` hidden with the `watch --log-file` arguments, then `removed`, and the original entry count.

- [ ] **Step 6: Commit**

```bash
git add -A
git commit -m "feat: trash commands, auto-purge, deletion CLI flags and docs"
```

---

## Self-Review (spec coverage)

- 1. Setup/autostart: single-instance lock and log file (Task 1); Windows/macOS/Linux autostart with idempotent install, uninstall, status (Task 2); `setup` with prerequisites, init, project registration, dry run first, real sync only with `--yes`, optional autostart, next steps (Task 3).
- 3. Status/conflicts: `status.json` recording, `status [--check]`, attention exit code (Task 4); new conflict-copy layout, `list/diff/restore/clear`, public `key_to_path` (Task 5).
- 2. Deletions: decision table with edit-beats-delete, trash, missing-home rule, mass-deletion guard with override, dry-run, stale-state pruning (Task 6); trash `list/restore/purge`, 30-day auto-purge, `--allow-mass-delete`, docs (Task 7). Sessions are never deleted (nothing in the engine touches them).
- Spec items intentionally left to manual verification: macOS LaunchAgent and Linux systemd/XDG behaviour at login (generated-file and command-sequence tests plus CI only); the Windows Startup launcher is exercised for real in Task 7 step 5 and then removed.
- Type/name consistency: `Paths.lock_file/watch_log/status_file/trash_dir` (Task 1) are the ones used by `autostart`, `status`, `trash` and `build_engine`; `build_engine(paths, allow_mass_delete=False)` is introduced in Task 5 and extended in Task 6; `Report.deleted/trashed` (Task 6) are read with `getattr(..., [])` in `status.record_config` (Task 4) so earlier tasks work before they exist; CLI markers `# <<handlers>>` / `# <<parsers>>` are created in Task 3 and re-emitted by every later edit.
