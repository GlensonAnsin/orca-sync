import os
import shutil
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
        return self.exchange / "devA" / "claude" / "app" / f"{sid}.jsonl"

    def test_exports_normalised(self):
        self.session()
        rep = self.run_export()
        self.assertEqual(rep.exported, [f"claude/app/{SID}.jsonl"])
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
        self.assertEqual((self.exchange / "devA" / "claude" / "app" / SID / "subagents" / "a.jsonl").read_bytes(), b"x\n")

    def test_dry_run_writes_nothing(self):
        self.session()
        rep = self.run_export(dry_run=True)
        self.assertEqual(len(rep.exported), 1)
        self.assertFalse(self.exchange.exists())

    def test_no_projects_dir(self):
        shutil.rmtree(self.home / "projects")
        self.assertEqual(self.run_export().exported, [])


if __name__ == "__main__":
    unittest.main()
