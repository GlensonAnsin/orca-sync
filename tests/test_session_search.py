import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from orca_sync.pathmap import Device, Manifest, Project, encode_path
from orca_sync.session_search import format_hits, search
from orca_sync.sync import Paths
from tests.helpers import write

SID_C = "11111111-1111-1111-1111-111111111111"
SID_X = "01a148eb-e4e1-7000-8000-000000000009"


def claude_line(role, text, ts="2026-01-02T03:04:05Z"):
    return json.dumps({"type": role, "timestamp": ts, "message": {"role": role, "content": text}}) + "\n"


def claude_parts(role, text):
    return json.dumps({"type": role, "message": {"content": [{"type": "text", "text": text}, {"type": "tool_use", "name": "x"}]}}) + "\n"


def codex_msg(role, text):
    return json.dumps({"type": "response_item", "timestamp": "t2",
                       "payload": {"type": "message", "role": role, "content": [{"type": "output_text", "text": text}]}}) + "\n"


def codex_meta(cwd):
    return json.dumps({"type": "session_meta", "payload": {"cwd": cwd}}) + "\n"


class SearchTests(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.tmp = Path(self._t.name)
        self.addCleanup(self._t.cleanup)
        self.root = self.tmp / "work" / "app"
        self.root.mkdir(parents=True)
        self.paths = Paths(self.tmp / "claude", self.tmp / "orca", exchange_dir=self.tmp / "ex",
                           codex_home=self.tmp / "codex")
        self.paths.root.mkdir()
        Device("x", {"app": str(self.root)}, device_id="me").save(self.paths.device)
        (self.paths.repo).mkdir()
        Manifest([Project("app")]).save(self.paths.manifest)
        # local Claude session
        enc = encode_path(str(self.root))
        self.claude_file = self.paths.claude_home / "projects" / enc / f"{SID_C}.jsonl"
        write(self.claude_file, claude_line("user", "How do I rotate the Frobnicator key?")
              + claude_parts("assistant", "Use the rotate command.\nThen restart.")
              + claude_line("user", "unrelated"))
        # local Codex session
        self.codex_file = self.tmp / "codex" / "sessions" / "2026" / "01" / "02" / f"rollout-2026-01-02T00-00-00-{SID_X}.jsonl"
        write(self.codex_file, codex_meta(str(self.root)) + codex_msg("assistant", "The Frobnicator is configured in app.toml"))
        # another device holds a copy of the Claude session and one session only it has
        other = self.paths.exchange / "dev2" / "claude" / "app"
        write(other / f"{SID_C}.jsonl", claude_line("user", "How do I rotate the Frobnicator key?"))
        write(other / "22222222-2222-2222-2222-222222222222.jsonl", claude_line("user", "Frobnicator only exists on dev2"))

    def find(self, q, **kw):
        return search(self.paths, q, **kw)

    def test_finds_across_agents_and_devices_and_dedupes(self):
        hits = self.find("frobnicator")
        ids = {(h.agent, h.session_id[:8]) for h in hits}
        self.assertEqual(ids, {("claude", "11111111"), ("codex", "01a148eb"), ("claude", "22222222")})
        shared = next(h for h in hits if h.session_id == SID_C)
        self.assertEqual(sorted(shared.devices), ["dev2", "me"])
        self.assertEqual([h.session_id for h in hits].count(SID_C), 1)   # one hit per match, not per copy
        only = next(h for h in hits if h.session_id.startswith("2222"))
        self.assertEqual(only.devices, ["dev2"])

    def test_snippet_role_timestamp_and_project(self):
        h = next(h for h in self.find("rotate command") if h.agent == "claude")
        self.assertEqual((h.role, h.project), ("assistant", "app"))
        self.assertIn("rotate command", h.snippet)
        self.assertNotIn("\n", h.snippet)

    def test_text_parts_and_non_text_are_handled(self):
        self.assertEqual(len(self.find("restart")), 1)
        self.assertEqual(self.find("tool_use"), [])           # structure is not searched, only message text

    def test_agent_project_and_since_filters(self):
        self.assertEqual({h.agent for h in self.find("frobnicator", agent="codex")}, {"codex"})
        self.assertEqual(self.find("frobnicator", project="nope"), [])
        old = time.time() - 90 * 86400
        os.utime(self.claude_file, (old, old))
        local_ids = {h.session_id for h in self.find("rotate", since_days=30) if "me" in h.devices}
        self.assertNotIn(SID_C, local_ids)

    def test_regex_limit_and_case(self):
        self.assertTrue(self.find(r"Frob\w+or", regex=True))
        self.assertEqual(len(self.find("frobnicator", limit=1)), 1)
        self.assertTrue(self.find("FROBNICATOR"))

    def test_no_match_and_bad_regex(self):
        self.assertEqual(self.find("zzzzzz"), [])
        with self.assertRaises(RuntimeError):
            self.find("(", regex=True)

    def test_format(self):
        lines = format_hits(self.find("rotate command"))
        self.assertIn("claude", lines[0])
        self.assertIn("app", lines[0])


if __name__ == "__main__":
    unittest.main()
