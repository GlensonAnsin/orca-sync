import tempfile
import unittest
from pathlib import Path
from orca_sync.sync import sync_once
from tests.helpers import make_device, make_remote, write


class FirstSyncTests(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.tmp = Path(self._t.name)
        self.addCleanup(self._t.cleanup)
        self.remote = make_remote(self.tmp)
        self.a = make_device(self.tmp, "a", self.remote)
        self.b = make_device(self.tmp, "b", self.remote)

    def kept_aside(self, paths, name):
        return [p for p in paths.conflicts.rglob(name) if p.is_file()]

    def test_a_new_device_adopts_the_shared_copy_and_keeps_its_own_aside(self):
        write(self.a.claude_home / "skills" / "tool.md", "MAIN SETUP")
        sync_once(self.a)
        write(self.b.claude_home / "skills" / "tool.md", "OLD LOCAL")
        write(self.b.claude_home / "skills" / "only-here.md", "mine")
        rep = sync_once(self.b)
        self.assertEqual((self.b.claude_home / "skills" / "tool.md").read_text(), "MAIN SETUP")
        self.assertEqual(rep.conflicts, ["files/skills/tool.md"])
        aside = self.kept_aside(self.b, "tool.md")
        self.assertEqual([p.read_text() for p in aside], ["OLD LOCAL"])
        sync_once(self.a)                                                     # the main device is unchanged
        self.assertEqual((self.a.claude_home / "skills" / "tool.md").read_text(), "MAIN SETUP")
        self.assertEqual((self.a.claude_home / "skills" / "only-here.md").read_text(), "mine")   # extras still merge in

    def test_dry_run_changes_nothing(self):
        write(self.a.claude_home / "skills" / "tool.md", "MAIN SETUP")
        sync_once(self.a)
        write(self.b.claude_home / "skills" / "tool.md", "OLD LOCAL")
        rep = sync_once(self.b, dry_run=True)
        self.assertEqual(rep.conflicts, ["files/skills/tool.md"])
        self.assertEqual((self.b.claude_home / "skills" / "tool.md").read_text(), "OLD LOCAL")
        self.assertEqual(self.kept_aside(self.b, "tool.md"), [])

    def test_later_edits_on_both_sides_still_keep_the_local_edit(self):
        write(self.a.claude_home / "skills" / "tool.md", "v1")
        sync_once(self.a)
        sync_once(self.b)
        write(self.a.claude_home / "skills" / "tool.md", "from A")
        sync_once(self.a)
        write(self.b.claude_home / "skills" / "tool.md", "from B")
        rep = sync_once(self.b)
        self.assertEqual(rep.conflicts, ["files/skills/tool.md"])
        self.assertEqual((self.b.claude_home / "skills" / "tool.md").read_text(), "from B")
        self.assertEqual([p.read_text() for p in self.kept_aside(self.b, "tool.md")], ["from A"])


if __name__ == "__main__":
    unittest.main()
