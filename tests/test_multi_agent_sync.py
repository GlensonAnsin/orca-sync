import tempfile
import unittest
from pathlib import Path
from orca_sync.agents.spec import AgentSpec
from orca_sync.sync import sync_once
from tests.helpers import make_device, make_remote, write


class MultiAgentSyncTests(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.tmp = Path(self._t.name)
        self.addCleanup(self._t.cleanup)
        remote = make_remote(self.tmp)
        self.a = make_device(self.tmp, "a", remote)
        self.b = make_device(self.tmp, "b", remote)
        self.ca, self.cb = self.tmp / "a" / "codex", self.tmp / "b" / "codex"
        for paths, home in ((self.a, self.ca), (self.b, self.cb)):
            paths.agents = [AgentSpec("codex", str(home), allow=["skills/**", "AGENTS.md"])]

    def test_codex_files_travel_between_devices(self):
        write(self.ca / "AGENTS.md", "be kind")
        write(self.ca / "auth.json", "secret-do-not-sync")
        sync_once(self.a)
        sync_once(self.b)
        self.assertEqual((self.cb / "AGENTS.md").read_text(), "be kind")
        self.assertFalse((self.cb / "auth.json").exists())
        write(self.cb / "AGENTS.md", "be kinder")
        sync_once(self.b)
        sync_once(self.a)
        self.assertEqual((self.ca / "AGENTS.md").read_text(), "be kinder")

    def test_claude_sync_still_works_with_agents_enabled(self):
        write(self.a.claude_home / "skills/foo/SKILL.md", "v1")
        sync_once(self.a)
        sync_once(self.b)
        self.assertEqual((self.b.claude_home / "skills/foo/SKILL.md").read_text(), "v1")


if __name__ == "__main__":
    unittest.main()
