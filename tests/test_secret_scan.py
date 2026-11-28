import tempfile
import unittest
from pathlib import Path
from orca_sync.secret_scan import scan_text, scan_file


class SecretScanTests(unittest.TestCase):
    def test_flags_secrets(self):
        cases = {
            "private key": "-----BEGIN RSA PRIVATE KEY-----\nabc",
            "bearer token": "Authorization: Bearer abcdefghijklmnopqrstuvwx",
            "api key": "key sk-abcdefghijklmnopqrstuvwxyz123456",
            "github token": "ghp_" + "a" * 36,
            "aws key": "AKIAABCDEFGHIJKLMNOP",
            "secret assignment": 'api_key = "abcdefghijklmnop"',
        }
        for name, text in cases.items():
            self.assertIn(name, scan_text(text), name)

    def test_clean_text(self):
        self.assertEqual(scan_text("# A skill\nUse the token carefully.\n"), [])

    def test_scan_file(self):
        with tempfile.TemporaryDirectory() as d:
            bad = Path(d) / "a.md"
            bad.write_text("-----BEGIN PRIVATE KEY-----", encoding="utf-8")
            ok = Path(d) / "b.md"
            ok.write_text("hello", encoding="utf-8")
            big = Path(d) / "c.bin"
            big.write_bytes(b"-----BEGIN PRIVATE KEY-----" + b"x" * 2_100_000)
            self.assertEqual(scan_file(bad), ["private key"])
            self.assertEqual(scan_file(ok), [])
            self.assertEqual(scan_file(big), [])


if __name__ == "__main__":
    unittest.main()
