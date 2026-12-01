import unittest
from orca_sync import allowlist


class AllowlistTests(unittest.TestCase):
    def test_allowed_paths(self):
        for rel in ["skills/foo/SKILL.md", "agents/a.md", "commands/c.md",
                    "CLAUDE.md", "keybindings.json"]:
            self.assertTrue(allowlist.is_allowed(rel), rel)

    def test_denied_paths(self):
        for rel in [".credentials.json", "settings.json", "history.jsonl",
                    "plugins/installed_plugins.json", "projects/x/abc.jsonl",
                    "skills/../.credentials.json", "/etc/passwd",
                    "skills/foo/secret.key", "skills/foo/credentials.txt",
                    "skills/foo/.git/config", "skills/foo/node_modules/x.js",
                    "skills/a.pem", "skills\\foo.md",
                    "skills/synced/abc_def/docx/SKILL.md"]:
            self.assertFalse(allowlist.is_allowed(rel), rel)

    def test_memory_match(self):
        self.assertEqual(
            allowlist.memory_match("projects/C--Users-X-p/memory/MEMORY.md"),
            ("C--Users-X-p", "MEMORY.md"))
        self.assertEqual(
            allowlist.memory_match("projects/e/memory/sub/n.md"), ("e", "sub/n.md"))
        self.assertIsNone(allowlist.memory_match("projects/e/other.jsonl"))
        self.assertIsNone(allowlist.memory_match("projects/e/memory/../x.md"))
        self.assertIsNone(allowlist.memory_match("projects/e/memory/"))


if __name__ == "__main__":
    unittest.main()
