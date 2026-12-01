import json
import shutil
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
        self.assertEqual(json.loads((self.tmp / "state.json").read_text()), {})


if __name__ == "__main__":
    unittest.main()
