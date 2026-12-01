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
