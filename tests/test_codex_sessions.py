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
