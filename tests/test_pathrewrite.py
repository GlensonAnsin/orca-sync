import unittest
from orca_sync.sessions.pathrewrite import PLACEHOLDER, localise_line, normalise_line

WIN_ROOT = r"C:\Users\a\app"
POSIX_ROOT = "/home/b/app"
WIN_LINE = rb'{"type":"user","cwd":"C:\\Users\\a\\app\\src","note":"C:\\Users\\a\\app\\src"}' + b"\n"


class PathRewriteTests(unittest.TestCase):
    def test_normalise_windows_only_touches_cwd(self):
        out = normalise_line(WIN_LINE, WIN_ROOT)
        self.assertEqual(
            out,
            rb'{"type":"user","cwd":"{{PROJECT_ROOT}}/src","note":"C:\\Users\\a\\app\\src"}' + b"\n")

    def test_root_itself(self):
        line = rb'{"cwd":"C:\\Users\\a\\app"}' + b"\n"
        self.assertEqual(normalise_line(line, WIN_ROOT), b'{"cwd":"' + PLACEHOLDER.encode() + b'"}\n')

    def test_localise_to_posix(self):
        norm = normalise_line(WIN_LINE, WIN_ROOT)
        self.assertIn(b'"cwd":"/home/b/app/src"', localise_line(norm, POSIX_ROOT))

    def test_roundtrip_windows_is_byte_identical(self):
        self.assertEqual(localise_line(normalise_line(WIN_LINE, WIN_ROOT), WIN_ROOT), WIN_LINE)

    def test_posix_to_windows(self):
        line = b'{"cwd":"/home/b/app/x/y"}\n'
        norm = normalise_line(line, POSIX_ROOT)
        self.assertEqual(norm, b'{"cwd":"{{PROJECT_ROOT}}/x/y"}\n')
        self.assertEqual(localise_line(norm, WIN_ROOT), rb'{"cwd":"C:\\Users\\a\\app\\x\\y"}' + b"\n")

    def test_windows_match_is_case_insensitive(self):
        line = rb'{"cwd":"c:\\users\\A\\APP\\z"}' + b"\n"
        self.assertEqual(normalise_line(line, WIN_ROOT), b'{"cwd":"{{PROJECT_ROOT}}/z"}\n')

    def test_cwd_outside_root_is_untouched(self):
        line = rb'{"cwd":"D:\\other\\place"}' + b"\n"
        self.assertIs(normalise_line(line, WIN_ROOT), line)

    def test_sibling_with_common_prefix_is_untouched(self):
        line = rb'{"cwd":"C:\\Users\\a\\app2"}' + b"\n"
        self.assertIs(normalise_line(line, WIN_ROOT), line)

    def test_line_without_cwd_is_same_object(self):
        line = b'{"type":"assistant"}\n'
        self.assertIs(normalise_line(line, WIN_ROOT), line)
        self.assertIs(localise_line(line, WIN_ROOT), line)

    def test_escaped_cwd_inside_message_text_is_untouched(self):
        line = rb'{"text":"he said \"cwd\": \"C:\\Users\\a\\app\""}' + b"\n"
        self.assertIs(normalise_line(line, WIN_ROOT), line)

    def test_non_ascii_path(self):
        root = "C:\\Users\\a\\café"
        line = '{"cwd":"C:\\\\Users\\\\a\\\\café\\\\x"}\n'.encode("utf-8")
        norm = normalise_line(line, root)
        self.assertEqual(norm, '{"cwd":"{{PROJECT_ROOT}}/x"}\n'.encode("utf-8"))
        self.assertEqual(localise_line(norm, root), line)


if __name__ == "__main__":
    unittest.main()
