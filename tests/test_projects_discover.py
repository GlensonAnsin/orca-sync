import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from orca_sync.pathmap import Device, Manifest, Project
from orca_sync.projects_discover import discover, format_candidates
from orca_sync.sync import Paths


def git(*a, cwd=None):
    subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True)


class DiscoverTests(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.tmp = Path(self._t.name)
        self.addCleanup(self._t.cleanup)
        self.home = self.tmp / "home"
        self.work = self.tmp / "work"
        for d in (self.home, self.work / "Alpha" / "sub", self.work / "beta", self.work / "x" / "app", self.work / "y" / "app"):
            d.mkdir(parents=True)
        self.claude = self.tmp / "claude"
        self.codex = self.tmp / "codex"
        self.claude.mkdir()
        self.codex.mkdir()
        self.paths = Paths(self.claude, self.tmp / "root", codex_home=self.codex)
        self.manifest = Manifest([])
        self.device = Device(str(self.tmp / "base"), {})

    def claude_json(self, *paths):
        (self.claude / ".claude.json").write_text(
            json.dumps({"projects": {str(p): {} for p in paths}}), encoding="utf-8")

    def run_discover(self):
        return discover(self.paths, self.manifest, self.device, home=self.home)

    def test_sources_are_merged_and_deduplicated(self):
        alpha = self.work / "Alpha"
        self.claude_json(alpha, str(alpha) + "/", self.work / "beta")
        toml = f"[projects.'{alpha.as_posix()}']\ntrust_level = \"trusted\"\n"
        (self.codex / "config.toml").write_text(toml, encoding="utf-8")
        got = {c.id: c for c in self.run_discover()}
        self.assertEqual(set(got), {"Alpha", "beta"})
        self.assertEqual(sorted(got["Alpha"].sources), ["claude", "codex"])
        self.assertEqual(got["beta"].sources, ["claude"])

    def test_missing_dirs_home_and_roots_are_dropped(self):
        self.claude_json(self.work / "gone", self.home, "/", "C:/", self.work / "beta")
        self.assertEqual([c.id for c in self.run_discover()], ["beta"])

    def test_codex_session_cwd_is_a_source(self):
        f = self.codex / "sessions" / "2026" / "01" / "01" / "rollout-x-01a148eb-e4e1-7000-8000-000000000001.jsonl"
        f.parent.mkdir(parents=True)
        f.write_text(json.dumps({"type": "session_meta", "payload": {"cwd": str(self.work / "beta")}}) + "\n",
                     encoding="utf-8")
        c = self.run_discover()[0]
        self.assertEqual((c.id, c.sources), ("beta", ["codex"]))

    def test_id_collisions_use_parent_name(self):
        self.claude_json(self.work / "x" / "app", self.work / "y" / "app")
        ids = sorted(c.id for c in self.run_discover())
        self.assertEqual(ids, ["x-app", "y-app"])

    def test_registered_flag_and_existing_id_reused(self):
        self.claude_json(self.work / "beta")
        self.manifest = Manifest([Project("my-beta")])
        self.device = Device(str(self.tmp / "base"), {"my-beta": str(self.work / "beta")})
        c = self.run_discover()[0]
        self.assertEqual((c.id, c.registered), ("my-beta", True))

    def test_nested_projects_are_marked(self):
        self.claude_json(self.work / "Alpha", self.work / "Alpha" / "sub")
        got = {c.id: c for c in self.run_discover()}
        self.assertEqual(got["sub"].nested_in, "Alpha")
        self.assertEqual(got["Alpha"].nested_in, "")

    def test_remote_is_detected_and_credentials_stripped(self):
        beta = self.work / "beta"
        git("init", "-q", cwd=beta)
        git("remote", "add", "origin", "https://user:secret-token@example.com/o/beta.git", cwd=beta)
        self.claude_json(beta)
        c = self.run_discover()[0]
        self.assertEqual(c.remote, "https://example.com/o/beta.git")
        self.assertNotIn("secret", c.remote)

    def test_format_lists_every_candidate(self):
        self.claude_json(self.work / "beta")
        lines = format_candidates(self.run_discover())
        self.assertTrue(any("beta" in l for l in lines))


if __name__ == "__main__":
    unittest.main()
