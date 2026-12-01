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
        f = self.exchange / dev / "claude" / pid / f"{sid}.jsonl"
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
        self.assertEqual(rep.created, [f"devA/claude/app/{SID}.jsonl"])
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
        sub = self.exchange / "devA" / "claude" / "app" / SID / "x"
        sub.mkdir(parents=True)
        (sub / "f.txt").write_bytes(b"hi")
        self.run_import()
        self.assertEqual((self.pdir / SID / "x" / "f.txt").read_bytes(), b"hi")

    def test_syncthing_dirs_are_ignored(self):
        (self.exchange / ".stfolder").mkdir(parents=True)
        self.assertEqual(self.run_import().created, [])


if __name__ == "__main__":
    unittest.main()
