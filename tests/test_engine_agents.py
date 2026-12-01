import tempfile
import unittest
from pathlib import Path
from orca_sync.agents.spec import AgentSpec
from orca_sync.engine import Engine
from orca_sync.pathmap import Device, Manifest, PathMapper
from tests.helpers import write

TOML_A = ('model = "gpt-5"\n\n[projects.\'c:\\a\']\ntrust_level = "trusted"\n\n'
          '[tui]\ntheme = "dark"\n')


class AgentEngineTests(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.tmp = Path(self._t.name)
        self.addCleanup(self._t.cleanup)
        self.home = self.tmp / "claude"
        self.codex = self.tmp / "codex"
        self.repo = self.tmp / "repo"
        for d in (self.home, self.codex, self.repo):
            d.mkdir()
        self.spec = AgentSpec("codex", str(self.codex),
                              allow=["skills/**", "AGENTS.md", "config.toml"],
                              transform={"config.toml": "projects-table"})
        self.mapper = PathMapper(Manifest([]), Device("x"))

    def engine(self):
        return Engine(self.home, self.repo, self.tmp / "state.json", self.tmp / "conflicts",
                      self.mapper, agents=[self.spec])

    def test_push_uses_agent_key_layout(self):
        write(self.codex / "skills/s/SKILL.md", "v1")
        write(self.codex / "AGENTS.md", "rules")
        rep = self.engine().run()
        self.assertEqual(sorted(rep.pushed), ["agents/codex/AGENTS.md", "agents/codex/skills/s/SKILL.md"])
        self.assertEqual((self.repo / "agents/codex/AGENTS.md").read_text(), "rules")

    def test_denied_files_are_ignored(self):
        write(self.codex / "auth.json", "{}")
        write(self.codex / "sessions/a.jsonl", "x")
        write(self.codex / "state_5.sqlite", "x")
        write(self.codex / "other.txt", "x")
        self.assertEqual(self.engine().run().pushed, [])

    def test_pull_creates_files_for_agent(self):
        write(self.repo / "agents/codex/skills/n/SKILL.md", "hi")
        rep = self.engine().run()
        self.assertEqual(rep.pulled, ["agents/codex/skills/n/SKILL.md"])
        self.assertEqual((self.codex / "skills/n/SKILL.md").read_text(), "hi")

    def test_unknown_agent_or_denied_repo_key_is_ignored(self):
        write(self.repo / "agents/nobody/x.md", "x")
        write(self.repo / "agents/codex/auth.json", "x")
        self.assertEqual(self.engine().run().pulled, [])

    def test_transform_push_hides_project_tables(self):
        (self.codex / "config.toml").write_bytes(TOML_A.encode())
        rep = self.engine().run()
        self.assertEqual(rep.pushed, ["agents/codex/config.toml"])
        pushed = (self.repo / "agents/codex/config.toml").read_text()
        self.assertIn("[tui]", pushed)
        self.assertNotIn("projects", pushed)

    def test_transform_pull_keeps_local_project_tables_and_is_stable(self):
        e = self.engine()
        (self.codex / "config.toml").write_bytes(TOML_A.encode())
        e.run(); e.save_state()
        # another device changed a non-project setting
        (self.repo / "agents/codex/config.toml").write_bytes(b'model = "gpt-6"\n\n[tui]\ntheme = "dark"\n')
        e2 = self.engine()
        rep = e2.run(); e2.save_state()
        self.assertEqual(rep.pulled, ["agents/codex/config.toml"])
        merged = (self.codex / "config.toml").read_text()
        self.assertIn('model = "gpt-6"', merged)
        self.assertIn("[projects.'c:\\a']", merged)
        rep = self.engine().run()
        self.assertEqual((rep.pushed, rep.pulled, rep.conflicts), ([], [], []))

    def test_unparseable_config_is_blocked_not_synced(self):
        (self.codex / "config.toml").write_bytes(b"[broken\nx = 1\n")
        rep = self.engine().run()
        self.assertEqual(rep.pushed, [])
        self.assertEqual(rep.blocked, [("agents/codex/config.toml", ["unparseable"])])

    def test_secret_in_transformed_file_is_blocked(self):
        (self.codex / "config.toml").write_bytes(b'api_key = "abcdefghijklmnopqrst"\n')
        rep = self.engine().run()
        self.assertEqual(rep.pushed, [])
        self.assertEqual(len(rep.blocked), 1)

    def test_claude_rules_unchanged_alongside_agents(self):
        write(self.home / "skills/a.md", "v1")
        rep = self.engine().run()
        self.assertEqual(rep.pushed, ["files/skills/a.md"])


if __name__ == "__main__":
    unittest.main()
