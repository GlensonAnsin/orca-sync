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
