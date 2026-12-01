import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from orca_sync import backups, crypto
from orca_sync.pathmap import Project
from orca_sync.sync import Paths, add_project, sync_once
from tests.helpers import make_device, make_remote, write

HERE = Path(__file__).parent
AGE = [sys.executable, str(HERE / "fake_age.py")]
KEYGEN = [sys.executable, str(HERE / "fake_age_keygen.py")]


def use_fakes(case):
    old = {k: os.environ.get(k) for k in ("ORCA_SYNC_AGE", "ORCA_SYNC_AGE_KEYGEN")}
    os.environ["ORCA_SYNC_AGE"] = " ".join(f'"{a}"' for a in AGE)
    os.environ["ORCA_SYNC_AGE_KEYGEN"] = " ".join(f'"{a}"' for a in KEYGEN)

    def restore():
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    case.addCleanup(restore)


class CodecTests(unittest.TestCase):
    def setUp(self):
        use_fakes(self)
        self._t = tempfile.TemporaryDirectory()
        self.tmp = Path(self._t.name)
        self.addCleanup(self._t.cleanup)
        self.paths = Paths(self.tmp / "claude", self.tmp / "root")
        self.paths.root.mkdir()

    def test_init_key_creates_identity_and_refuses_to_overwrite(self):
        recipient = crypto.init_key(self.paths)
        self.assertTrue(recipient.startswith("age1"))
        self.assertTrue(self.paths.identity_file.is_file())
        with self.assertRaises(RuntimeError):
            crypto.init_key(self.paths)

    def test_roundtrip_is_nondeterministic_and_wrong_key_fails(self):
        crypto.init_key(self.paths)
        codec = crypto.AgeCodec(crypto.find_age(), crypto.find_keygen(), self.paths.identity_file, self.paths.crypto_cache)
        c1, c2 = codec.encrypt(b"secret text"), codec.encrypt(b"secret text")
        self.assertNotEqual(c1, c2)
        self.assertNotIn(b"secret text", c1)
        self.assertEqual(codec.decrypt(c1), b"secret text")
        other = Paths(self.tmp / "c2", self.tmp / "root2")
        other.root.mkdir()
        crypto.init_key(other)
        wrong = crypto.AgeCodec(crypto.find_age(), crypto.find_keygen(), other.identity_file, other.crypto_cache)
        with self.assertRaises(RuntimeError):
            wrong.decrypt(c1)

    def test_import_key_validates_and_installs(self):
        src = self.tmp / "k.txt"
        src.write_text("# public key: age1abc\nAGE-SECRET-KEY-X\n", encoding="utf-8")
        crypto.import_key(self.paths, src)
        self.assertEqual(self.paths.identity_file.read_text(encoding="utf-8"), src.read_text(encoding="utf-8"))
        with self.assertRaises(RuntimeError):
            crypto.import_key(self.paths, src)
        bad = self.tmp / "bad.txt"
        bad.write_text("nothing useful", encoding="utf-8")
        with self.assertRaises(RuntimeError):
            crypto.import_key(self.paths, bad, force=True)

    def test_get_codec_is_plain_without_marker_and_strict_with_it(self):
        (self.paths.repo).mkdir()
        self.assertFalse(crypto.get_codec(self.paths).encrypting)
        (self.paths.repo / ".orca-encrypted").write_text("1", encoding="utf-8")
        with self.assertRaises(RuntimeError) as ctx:
            crypto.get_codec(self.paths)
        self.assertIn("import-key", str(ctx.exception))
        crypto.init_key(self.paths)
        self.assertTrue(crypto.get_codec(self.paths).encrypting)

    def test_missing_age_binary_gives_a_clear_error(self):
        crypto.init_key(self.paths)
        os.environ["ORCA_SYNC_AGE"] = "definitely-not-an-age-binary"
        with self.assertRaises(RuntimeError) as ctx:
            crypto.AgeCodec(crypto.find_age(), crypto.find_keygen(), self.paths.identity_file,
                            self.paths.crypto_cache).encrypt(b"x")
        self.assertIn("age", str(ctx.exception).lower())


class EncryptedSyncTests(unittest.TestCase):
    def setUp(self):
        use_fakes(self)
        self._t = tempfile.TemporaryDirectory()
        self.tmp = Path(self._t.name)
        self.addCleanup(self._t.cleanup)
        self.remote = make_remote(self.tmp)
        self.a = make_device(self.tmp, "a", self.remote)
        self.b = make_device(self.tmp, "b", self.remote)
        write(self.a.claude_home / "skills/s.md", "PLAINTEXT-SKILL-BODY")
        sync_once(self.a)
        sync_once(self.b)

    def enable(self):
        crypto.init_key(self.a)
        crypto.enable(self.a, dry_run=False)
        shutil.copyfile(self.a.identity_file, self.b.root / "age-key.txt")

    def repo_file(self, paths, key):
        return (paths.repo / key).read_bytes()

    def test_enable_encrypts_contents_but_not_names_or_manifest(self):
        add_project(self.a, Project("p1"))
        self.enable()
        sync_once(self.a)                                    # fetch + reset to the new origin state
        raw = self.repo_file(self.a, "files/skills/s.md")
        self.assertNotIn(b"PLAINTEXT-SKILL-BODY", raw)
        self.assertTrue((self.a.repo / ".orca-encrypted").exists())
        self.assertEqual(json.loads((self.a.repo / "projects.json").read_text())["projects"][0]["id"], "p1")

    def test_dry_run_enable_changes_nothing(self):
        crypto.init_key(self.a)
        lines = crypto.enable(self.a, dry_run=True)
        self.assertTrue(any("files/skills/s.md" in l for l in lines))
        self.assertFalse((self.a.repo / ".orca-encrypted").exists())
        self.assertIn(b"PLAINTEXT-SKILL-BODY", self.repo_file(self.a, "files/skills/s.md"))

    def test_two_devices_sync_through_an_encrypted_repo(self):
        self.enable()
        write(self.a.claude_home / "skills/new.md", "NEW-ENCRYPTED-CONTENT")
        sync_once(self.a)
        sync_once(self.b)
        self.assertEqual((self.b.claude_home / "skills/new.md").read_text(), "NEW-ENCRYPTED-CONTENT")
        self.assertNotIn(b"NEW-ENCRYPTED-CONTENT", self.repo_file(self.b, "files/skills/new.md"))
        write(self.b.claude_home / "skills/new.md", "EDITED-ON-B")
        sync_once(self.b)
        sync_once(self.a)
        self.assertEqual((self.a.claude_home / "skills/new.md").read_text(), "EDITED-ON-B")

    def test_unchanged_files_are_not_reencrypted(self):
        self.enable()
        sync_once(self.a)
        before = self.repo_file(self.a, "files/skills/s.md")
        sync_once(self.a)
        sync_once(self.a)
        self.assertEqual(self.repo_file(self.a, "files/skills/s.md"), before)

    def test_device_without_the_key_refuses_to_sync(self):
        crypto.init_key(self.a)
        crypto.enable(self.a, dry_run=False)
        with self.assertRaises(RuntimeError) as ctx:
            sync_once(self.b)
        self.assertIn("encrypted", str(ctx.exception))
        self.assertEqual((self.b.claude_home / "skills/s.md").read_text(), "PLAINTEXT-SKILL-BODY")  # untouched

    def test_restore_decrypts_old_versions(self):
        self.enable()
        sync_once(self.a)
        write(self.a.claude_home / "skills/s.md", "SECOND-VERSION")
        sync_once(self.a)
        enc_commit = backups.list_backups(self.a)[1].commit                  # state after enabling
        backups.restore(self.a, enc_commit, key="files/skills/s.md")
        self.assertEqual((self.a.claude_home / "skills/s.md").read_text(), "PLAINTEXT-SKILL-BODY")

    def test_conflict_copies_are_stored_decrypted_locally(self):
        self.enable()
        write(self.a.claude_home / "skills/s.md", "FROM-A")
        write(self.b.claude_home / "skills/s.md", "FROM-B")
        sync_once(self.a)
        rep = sync_once(self.b)
        self.assertEqual(rep.conflicts, ["files/skills/s.md"])
        saved = [p.read_text() for p in self.b.conflicts.rglob("s.md")]
        self.assertEqual(saved, ["FROM-A"])


if __name__ == "__main__":
    unittest.main()
