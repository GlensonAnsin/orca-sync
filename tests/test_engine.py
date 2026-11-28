import tempfile
import unittest
from pathlib import Path
from orca_sync.engine import Engine
from orca_sync.pathmap import Device, Manifest, PathMapper, Project, encode_path
from tests.helpers import write


class EngineTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        self.home = self.tmp / "claude"
        self.repo = self.tmp / "repo"
        self.home.mkdir()
        self.repo.mkdir()
        self.dev = Device(base_dir=r"C:\p")
        self.mapper = PathMapper(Manifest([Project("myapp")]), self.dev)

    def engine(self):
        return Engine(self.home, self.repo, self.tmp / "state.json",
                      self.tmp / "conflicts", self.mapper)

    def test_push_new_local_file(self):
        write(self.home / "skills/a/SKILL.md", "v1")
        e = self.engine()
        rep = e.run()
        self.assertEqual(rep.pushed, ["files/skills/a/SKILL.md"])
        self.assertEqual((self.repo / "files/skills/a/SKILL.md").read_text(), "v1")

    def test_pull_new_repo_file(self):
        write(self.repo / "files/agents/x.md", "hi")
        rep = self.engine().run()
        self.assertEqual(rep.pulled, ["files/agents/x.md"])
        self.assertEqual((self.home / "agents/x.md").read_text(), "hi")

    def test_ignores_non_allowlisted(self):
        write(self.home / ".credentials.json", "{}")
        write(self.home / "history.jsonl", "x")
        self.assertEqual(self.engine().run().pushed, [])

    def test_memory_is_mapped_by_project_id(self):
        enc = encode_path(r"C:\p\myapp")
        write(self.home / f"projects/{enc}/memory/MEMORY.md", "m")
        rep = self.engine().run()
        self.assertEqual(rep.pushed, ["memory/myapp/MEMORY.md"])

    def test_memory_for_unknown_project_is_skipped(self):
        write(self.home / "projects/other-folder/memory/MEMORY.md", "m")
        self.assertEqual(self.engine().run().pushed, [])

    def test_repo_memory_for_unknown_project_is_skipped(self):
        write(self.repo / "memory/nobody/MEMORY.md", "m")
        self.assertEqual(self.engine().run().pulled, [])

    def test_repo_traversal_key_is_ignored(self):
        write(self.repo / "files/skills/../../evil.md", "x")
        rep = self.engine().run()
        self.assertEqual(rep.pulled, [])

    def test_conflict_local_wins_and_repo_version_saved(self):
        write(self.home / "skills/a.md", "base")
        e = self.engine()
        e.run(); e.save_state()
        write(self.home / "skills/a.md", "local")
        write(self.repo / "files/skills/a.md", "remote")
        rep = self.engine().run()
        self.assertEqual(rep.conflicts, ["files/skills/a.md"])
        self.assertEqual((self.repo / "files/skills/a.md").read_text(), "local")
        saved = list((self.tmp / "conflicts").rglob("*"))
        self.assertTrue(any(p.is_file() and p.read_text() == "remote" for p in saved))

    def test_remote_change_pulls_when_local_unchanged(self):
        write(self.home / "skills/a.md", "base")
        e = self.engine()
        e.run(); e.save_state()
        write(self.repo / "files/skills/a.md", "remote")
        rep = self.engine().run()
        self.assertEqual(rep.pulled, ["files/skills/a.md"])
        self.assertEqual((self.home / "skills/a.md").read_text(), "remote")

    def test_secret_is_blocked(self):
        write(self.home / "skills/s.md", "-----BEGIN PRIVATE KEY-----")
        rep = self.engine().run()
        self.assertEqual(rep.pushed, [])
        self.assertEqual(rep.blocked, [("files/skills/s.md", ["private key"])])
        self.assertFalse((self.repo / "files/skills/s.md").exists())

    def test_dry_run_changes_nothing(self):
        write(self.home / "skills/a.md", "v1")
        write(self.repo / "files/agents/x.md", "hi")
        e = self.engine()
        rep = e.run(dry_run=True)
        self.assertEqual(rep.pushed, ["files/skills/a.md"])
        self.assertEqual(rep.pulled, ["files/agents/x.md"])
        self.assertFalse((self.repo / "files/skills/a.md").exists())
        self.assertFalse((self.home / "agents/x.md").exists())


if __name__ == "__main__":
    unittest.main()
