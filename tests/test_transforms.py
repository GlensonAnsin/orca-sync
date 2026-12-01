import unittest
from orca_sync.agents.transforms import TRANSFORMS

T = TRANSFORMS["projects-table"]

LOCAL = (
    'model = "gpt-5"\n'
    "\n"
    "[projects.'c:\\laragon\\www\\lms']\n"
    'trust_level = "trusted"\n'
    "\n"
    "[tui]\n"
    "theme = 'dark'\n"
    "\n"
    "[projects.'c:\\laragon\\www\\app']\n"
    'trust_level = "untrusted"\n'
).encode("utf-8")


class TransformTests(unittest.TestCase):
    def test_push_drops_project_tables_only(self):
        out = T.push(LOCAL).decode("utf-8")
        self.assertIn('model = "gpt-5"', out)
        self.assertIn("[tui]", out)
        self.assertNotIn("projects", out)
        self.assertNotIn("trust_level", out)
        self.assertTrue(out.endswith("\n") and not out.endswith("\n\n"))

    def test_pull_keeps_local_project_tables(self):
        remote = T.push(LOCAL).replace(b"gpt-5", b"gpt-6")
        local = (
            'model = "gpt-5"\n\n'
            "[projects.'/home/me/x']\n"
            'trust_level = "trusted"\n'
        ).encode("utf-8")
        merged = T.pull(remote, local).decode("utf-8")
        self.assertIn('model = "gpt-6"', merged)
        self.assertIn("[tui]", merged)
        self.assertIn("[projects.'/home/me/x']", merged)
        self.assertNotIn("laragon", merged)

    def test_pull_without_local_file(self):
        remote = T.push(LOCAL)
        self.assertEqual(T.pull(remote, None), remote)

    def test_push_of_pull_is_stable(self):
        remote = T.push(LOCAL)
        for local in (LOCAL, None, b'[projects."/a"]\nx = 1\n', b""):
            self.assertEqual(T.push(T.pull(remote, local)), remote)

    def test_empty_and_projects_only(self):
        self.assertEqual(T.push(b""), b"")
        self.assertEqual(T.push(b"[projects.'a']\nx = 1\n"), b"")

    def test_unparseable_header_raises(self):
        with self.assertRaises(ValueError):
            T.push(b"[broken\nx = 1\n")

    def test_invalid_utf8_raises_value_error(self):
        with self.assertRaises(ValueError):
            T.push(b"\xff\xfe\x00bad")


if __name__ == "__main__":
    unittest.main()
