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
