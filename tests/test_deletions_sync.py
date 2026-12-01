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
