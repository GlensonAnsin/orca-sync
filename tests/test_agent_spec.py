import json
import tempfile
import unittest
from pathlib import Path
from orca_sync.agents.spec import AgentSpec, glob_to_regex, load_specs


class GlobTests(unittest.TestCase):
    def test_globs(self):
        self.assertTrue(glob_to_regex("skills/**").match("skills/a/b/SKILL.md"))
        self.assertFalse(glob_to_regex("skills/**").match("other/a.md"))
        self.assertTrue(glob_to_regex("*.md").match("a.md"))
        self.assertFalse(glob_to_regex("*.md").match("sub/a.md"))
        self.assertTrue(glob_to_regex("**/x.md").match("x.md"))
        self.assertTrue(glob_to_regex("**/x.md").match("a/b/x.md"))
        self.assertTrue(glob_to_regex("a?.md").match("ab.md"))


class SpecTests(unittest.TestCase):
    def spec(self, **kw):
        return AgentSpec("x", "~/.x", **kw)

    def test_allow_and_deny(self):
        s = self.spec(allow=["skills/**", "AGENTS.md"], deny=["skills/.system/**"])
        self.assertTrue(s.matches("skills/a/SKILL.md"))
        self.assertTrue(s.matches("AGENTS.md"))
        self.assertFalse(s.matches("skills/.system/x.md"))
        self.assertFalse(s.matches("other.txt"))

    def test_global_deny_beats_allow(self):
        s = self.spec(allow=["**"])
        for rel in ["auth.json", "skills/token-notes.md", "sessions/a.jsonl",
                    "node_modules/p/i.js", "state_5.sqlite", "x.sqlite-wal",
                    "logs/a.txt", "sub/cache/x", "a/.sandbox-secrets/k", "key.pem",
                    "opencode.db", "my.log", "oauth_client.json"]:
            self.assertFalse(s.matches(rel), rel)
        self.assertTrue(s.matches("skills/ok/SKILL.md"))

    def test_traversal_and_absolute_rejected(self):
        s = self.spec(allow=["**"])
        for rel in ["../x", "a/../b", "/etc/passwd", "a\\b"]:
            self.assertFalse(s.matches(rel), rel)

    def test_transform_for(self):
        s = self.spec(allow=["config.toml"], transform={"config.toml": "projects-table"})
        self.assertEqual(s.transform_for("config.toml"), "projects-table")
        self.assertIsNone(s.transform_for("other"))

    def test_iter_rel_files_prunes_denied_dirs(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            for rel in ["skills/a/SKILL.md", "node_modules/p/i.js", "sessions/s.jsonl",
                        "auth.json", "AGENTS.md"]:
                (d / rel).parent.mkdir(parents=True, exist_ok=True)
                (d / rel).write_text("x", encoding="utf-8")
            s = AgentSpec("x", str(d), allow=["**"])
            self.assertEqual(sorted(s.iter_rel_files()), ["AGENTS.md", "skills/a/SKILL.md"])

    def test_missing_home_yields_nothing(self):
        self.assertEqual(list(AgentSpec("x", "/definitely/not/here", allow=["**"]).iter_rel_files()), [])


class LoadSpecsTests(unittest.TestCase):
    def test_builtins(self):
        ids = {s.id for s in load_specs(None)}
        self.assertEqual(ids, {"codex", "opencode"})

    def test_opencode_skips_orca_managed_plugins(self):
        oc = {s.id: s for s in load_specs(None)}["opencode"]
        self.assertTrue(oc.matches("plugins/mine.js"))
        self.assertTrue(oc.matches("opencode.jsonc"))
        self.assertFalse(oc.matches("plugins/orca-opencode-status.js"))
        self.assertFalse(oc.matches("plugins/orca-opencode-status-tui/tui.js"))

    def test_user_file_adds_and_overrides(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "agents.json"
            f.write_text(json.dumps({"agents": {
                "aider": {"home": "~/.aider", "allow": ["*.conf.yml"]},
                "codex": {"home": "~/custom-codex", "allow": ["AGENTS.md"]},
                "claude": {"home": "~/nope", "allow": ["**"]},
            }}), encoding="utf-8")
            specs = {s.id: s for s in load_specs(f)}
            self.assertEqual(set(specs), {"codex", "opencode", "aider"})
            self.assertEqual(specs["codex"].home, "~/custom-codex")
            self.assertEqual(specs["aider"].allow, ["*.conf.yml"])

    def test_bad_input(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "agents.json"
            f.write_text("{not json", encoding="utf-8")
            with self.assertRaises(RuntimeError):
                load_specs(f)
            f.write_text(json.dumps({"agents": {"Bad Id": {"home": "~", "allow": []}}}), encoding="utf-8")
            with self.assertRaises(RuntimeError):
                load_specs(f)


if __name__ == "__main__":
    unittest.main()
